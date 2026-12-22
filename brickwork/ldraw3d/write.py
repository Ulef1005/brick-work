"""Write a loaded LDraw model as an instanced GLB, its gzip copy and the instance-table sidecar.

Ported with review from the B4 spike's converter: `quantize_int16`, `quantize_positions`,
`encode_oct8`, `pad4`, `compact`, `GlbWriter`, `write_glb`, `prefix_ends` and the part of
`convert` that builds the GLB and the instance table. Only the spike's `--fix-subgroups` mode
exists: the batch geometry is `mesh.meshes` (nested part groups baked in, winding of mirrored
batches already swapped) and the edges are `mesh.edges` (world space, deduplicated).
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import struct
import tempfile
from typing import Any, Iterator, Optional, Sequence

import meshoptimizer as mo
import numpy as np

from .colour import Library, Mat
from .load import Model, load, m4_decompose, m4_det3
from .mesh import (
    MeshGroup,
    _collect_parts,
    _GeometryCache,
    _merge_material_chunks,
    _resolve_edge_colour,
    edges,
    first_occurrence_unique,
    loose_meshes,
    meshes,
)
from .meshopt import encode_filter_oct

CONVERTER_VERSION = 5
"""Bumped on any change of the written files; the golden test compares them byte for byte."""

POSITION_BITS = 14
NORMAL_BITS = 10
GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942
BYTE = 5120
SHORT = 5122
UNSIGNED_SHORT = 5123
UNSIGNED_INT = 5125
FLOAT = 5126
EXTENSIONS_USED = ["EXT_mesh_gpu_instancing", "EXT_meshopt_compression", "KHR_mesh_quantization"]
EXTENSIONS_REQUIRED = ["EXT_meshopt_compression", "KHR_mesh_quantization"]
_INDEX_KINDS = ("idx_tri", "idx_line")


@dataclass
class Stats:
    """Summary of one conversion, printed as JSON by `python -m brickwork.ldraw3d`."""

    instances: int
    batches: int
    triangles: int
    max_step: int
    warnings: list[str] = field(default_factory=list)
    converter_version: int = CONVERTER_VERSION


def js_round(x: np.ndarray) -> np.ndarray:
    """Round to nearest with ties toward +infinity, as JavaScript's Math.round."""
    fl = np.floor(x)
    return fl + ((x - fl) >= 0.5)


def quantize_int16(v: np.ndarray, bits: int) -> np.ndarray:
    """Quantise values in [-1, 1] to `bits`-bit signed normalised values stored in int16.

    As gltf-transform's quantizeAttribute: the magnitude is rounded to `2**(bits-1) - 1` steps and
    its high bits are repeated in the low bits, so that dividing by 32767 gives the value back.
    """
    if not 9 <= bits <= 16:
        raise ValueError(f"bits must be 9 to 16, got {bits}")
    qb = bits - 1
    scale = (1 << qb) - 1
    lo = 15 - qb
    hi = 2 * qb - 15
    v = np.clip(np.asarray(v, dtype=np.float64), -1.0, 1.0)
    r = js_round(np.abs(v) * scale).astype(np.int32)
    val = (r << lo) | (r >> hi)
    return (val * np.sign(v).astype(np.int32)).astype(np.int16)


def gl_invert(a: list[float]) -> list[float]:
    """Invert a column-major 4x4 matrix as gl-matrix's mat4.invert (plain doubles)."""
    a00, a01, a02, a03 = a[0], a[1], a[2], a[3]
    a10, a11, a12, a13 = a[4], a[5], a[6], a[7]
    a20, a21, a22, a23 = a[8], a[9], a[10], a[11]
    a30, a31, a32, a33 = a[12], a[13], a[14], a[15]
    b00 = a00 * a11 - a01 * a10
    b01 = a00 * a12 - a02 * a10
    b02 = a00 * a13 - a03 * a10
    b03 = a01 * a12 - a02 * a11
    b04 = a01 * a13 - a03 * a11
    b05 = a02 * a13 - a03 * a12
    b06 = a20 * a31 - a21 * a30
    b07 = a20 * a32 - a22 * a30
    b08 = a20 * a33 - a23 * a30
    b09 = a21 * a32 - a22 * a31
    b10 = a21 * a33 - a23 * a31
    b11 = a22 * a33 - a23 * a32
    det = 1.0 / (b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06)
    return [
        (a11 * b11 - a12 * b10 + a13 * b09) * det,
        (a02 * b10 - a01 * b11 - a03 * b09) * det,
        (a31 * b05 - a32 * b04 + a33 * b03) * det,
        (a22 * b04 - a21 * b05 - a23 * b03) * det,
        (a12 * b08 - a10 * b11 - a13 * b07) * det,
        (a00 * b11 - a02 * b08 + a03 * b07) * det,
        (a32 * b02 - a30 * b05 - a33 * b01) * det,
        (a20 * b05 - a22 * b02 + a23 * b01) * det,
        (a10 * b10 - a11 * b08 + a13 * b06) * det,
        (a01 * b08 - a00 * b10 - a03 * b06) * det,
        (a30 * b04 - a31 * b02 + a33 * b00) * det,
        (a21 * b02 - a20 * b04 - a23 * b00) * det,
        (a11 * b07 - a10 * b09 - a12 * b06) * det,
        (a00 * b09 - a01 * b07 + a02 * b06) * det,
        (a31 * b01 - a30 * b03 - a32 * b00) * det,
        (a20 * b03 - a21 * b01 + a22 * b00) * det,
    ]


def node_transform(arrays: list[np.ndarray]) -> tuple[np.ndarray, float]:
    """Return the quantisation volume (centre, half of the largest extent) of position arrays."""
    mn = np.min([np.asarray(a).min(axis=0) for a in arrays], axis=0).astype(np.float64)
    mx = np.max([np.asarray(a).max(axis=0) for a in arrays], axis=0).astype(np.float64)
    scale = float(np.max((mx - mn) / 2))
    off = mn + (mx - mn) / 2
    if not np.isfinite(scale) or scale <= 0.0:
        scale = 1.0
    return off, scale


def quantize_positions(pos: np.ndarray, off: np.ndarray, scale: float) -> np.ndarray:
    """Map positions into the [-1, 1] cube of (off, scale) and quantise them to 14-bit int16.

    As gltf-transform: the inverse node transform is applied in doubles, stored as float32, then
    quantised.
    """
    s = scale
    m = gl_invert([s, 0, 0, 0, 0, s, 0, 0, 0, 0, s, 0, float(off[0]), float(off[1]), float(off[2]), 1])
    x = pos[:, 0].astype(np.float64)
    y = pos[:, 1].astype(np.float64)
    z = pos[:, 2].astype(np.float64)
    out = np.empty((len(pos), 3), dtype=np.float64)
    out[:, 0] = m[0] * x + m[4] * y + m[8] * z + m[12]
    out[:, 1] = m[1] * x + m[5] * y + m[9] * z + m[13]
    out[:, 2] = m[2] * x + m[6] * y + m[10] * z + m[14]
    return quantize_int16(out.astype(np.float32).astype(np.float64), POSITION_BITS)


def compact(prim_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (source vertex ids in order of first use, remapped indices), as compactPrimitive."""
    flat = np.asarray(prim_idx).reshape(-1)
    first, remap = first_occurrence_unique(flat.reshape(-1, 1).astype(np.uint32))
    return flat[first].astype(np.int64), remap.astype(np.uint32)


def encode_oct8(nor_i16: np.ndarray) -> np.ndarray:
    """Quantised int16 normals -> float -> 8-bit octahedral filter (int8, stride 4)."""
    f = np.maximum(nor_i16.astype(np.float32) / np.float32(32767.0), np.float32(-1.0))
    return encode_filter_oct(f.astype(np.float32))


def pad4(b: bytes) -> bytes:
    """Pad bytes with zeros to a multiple of 4."""
    return b + b"\0" * ((4 - len(b) % 4) % 4)


class GlbWriter:
    """Collect accessors (deduplicated by content) and encode them with EXT_meshopt_compression.

    As gltf-transform's writer: one TRIANGLES view per index size for all triangle indices, one
    INDICES view per index size for line indices, one ATTRIBUTES view per vertex accessor (normals
    with the OCTAHEDRAL filter), and an uncompressed fallback buffer with no data.
    """

    def __init__(self) -> None:
        self.acc: list[dict[str, Any]] = []
        self._dedup: dict[tuple, int] = {}
        self.bin = b""
        self.fallback_len = 0

    def add(
        self,
        kind: str,
        arr: np.ndarray,
        gltype: str,
        comp: int,
        normalized: bool,
        mn: Optional[list] = None,
        mx: Optional[list] = None,
    ) -> int:
        """Add an accessor (or find an equal one) and return its index."""
        arr = np.ascontiguousarray(arr)
        digest = hashlib.sha1(arr.tobytes()).digest()
        key = (kind, gltype, comp, normalized, arr.dtype.str, arr.shape, digest)
        i = self._dedup.get(key)
        if i is None:
            i = len(self.acc)
            self.acc.append(
                {"kind": kind, "type": gltype, "comp": comp, "norm": normalized, "arr": arr, "min": mn, "max": mx}
            )
            self._dedup[key] = i
        return i

    def encode(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Encode every view; return (accessors, bufferViews) and set `bin` and `fallback_len`."""
        views: dict[tuple, dict[str, Any]] = {}
        order: list[dict[str, Any]] = []
        placed: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for i, a in enumerate(self.acc):
            kind = a["kind"]
            arr = a["arr"]
            if kind in _INDEX_KINDS:
                stride = arr.dtype.itemsize
                key: tuple = (kind, stride)
            else:
                stride = arr.shape[1] * arr.dtype.itemsize
                key = (kind, i)
            v = views.get(key)
            if v is None:
                v = {"kind": kind, "parts": [], "len": 0, "stride": stride}
                views[key] = v
                order.append(v)
            d: dict[str, Any] = {
                "type": a["type"],
                "componentType": a["comp"],
                "count": len(arr),
                "normalized": a["norm"],
                "byteOffset": v["len"],
            }
            if a["min"] is not None:
                d["min"] = a["min"]
                d["max"] = a["max"]
            v["parts"].append(arr)
            v["len"] += arr.nbytes
            placed.append((d, v))
        chunks: list[bytes] = []
        bin_off = 0
        fb_off = 0
        buffer_views: list[dict[str, Any]] = []
        for v in order:
            kind = v["kind"]
            if kind in _INDEX_KINDS:
                idx = np.concatenate([p.astype(np.uint32) for p in v["parts"]])
                nverts = int(idx.max()) + 1 if len(idx) else 0
                if kind == "idx_tri":
                    enc = mo.encode_index_buffer(idx, len(idx), nverts)
                    mode = "TRIANGLES"
                else:
                    enc = mo.encode_index_sequence(idx, len(idx), nverts)
                    mode = "INDICES"
                count = len(idx)
                flen = count * v["stride"]
                ext = {"buffer": 0, "byteOffset": bin_off, "byteLength": 0, "byteStride": v["stride"], "mode": mode, "count": count}
                bv: dict[str, Any] = {"buffer": 1, "byteOffset": fb_off, "byteLength": flen, "target": 34963}
            else:
                arr = v["parts"][0]
                raw = arr.view(np.uint8).reshape(len(arr), -1)
                enc = mo.encode_vertex_buffer(raw, len(arr), raw.shape[1])
                count = len(arr)
                flen = arr.nbytes
                ext = {"buffer": 0, "byteOffset": bin_off, "byteLength": 0, "byteStride": raw.shape[1], "mode": "ATTRIBUTES", "count": count}
                if kind == "nor":
                    ext["filter"] = "OCTAHEDRAL"
                bv = {"buffer": 1, "byteOffset": fb_off, "byteLength": flen}
                if kind in ("pos", "nor"):
                    bv["byteStride"] = raw.shape[1]
                    bv["target"] = 34962
            data = bytes(enc)
            ext["byteLength"] = len(data)
            bv["extensions"] = {"EXT_meshopt_compression": ext}
            padded = pad4(data)
            chunks.append(padded)
            bin_off += len(padded)
            fb_off += (flen + 3) // 4 * 4
            v["index"] = len(buffer_views)
            buffer_views.append(bv)
        accessors = []
        for d, v in placed:
            d["bufferView"] = v["index"]
            accessors.append(d)
        self.bin = b"".join(chunks)
        self.fallback_len = fb_off
        return accessors, buffer_views


def write_glb(js: dict[str, Any], binb: bytes) -> bytes:
    """Return the GLB container: header, JSON chunk (space padded) and BIN chunk (zero padded)."""
    jb = json.dumps(js, separators=(",", ":"), allow_nan=False).encode("utf-8")
    jb += b" " * ((4 - len(jb) % 4) % 4)
    binb = pad4(binb)
    total = 12 + 8 + len(jb) + 8 + len(binb)
    return b"".join(
        [
            struct.pack("<III", GLB_MAGIC, 2, total),
            struct.pack("<II", len(jb), CHUNK_JSON),
            jb,
            struct.pack("<II", len(binb), CHUNK_BIN),
            binb,
        ]
    )


def prefix_ends(end_at: dict[int, int], max_step: int) -> list[int]:
    """Turn {step: count after the step} into a list per step 0..max_step (carried forward)."""
    out: list[int] = []
    last = 0
    for s in range(max_step + 1):
        if s in end_at:
            last = end_at[s]
        out.append(last)
    return out


def material_json(m: Mat) -> dict[str, Any]:
    """glTF material of an LDraw colour (face or edge), as the spike's Mat.json."""
    d: dict[str, Any] = {"name": m.name, "extras": {"code": m.code}, "pbrMetallicRoughness": {}}
    pbr = d["pbrMetallicRoughness"]
    col = [float(c) for c in m.rgb] + [float(m.alpha)]
    if col != [1.0, 1.0, 1.0, 1.0]:
        pbr["baseColorFactor"] = col
    pbr["metallicFactor"] = float(m.metal)
    if m.rough != 1:
        pbr["roughnessFactor"] = float(m.rough)
    if m.emissive is not None and max(m.emissive) > 0:
        d["emissiveFactor"] = [float(c) for c in m.emissive]
    if m.transparent:
        d["alphaMode"] = "BLEND"
    return d


def _code_str(colour: int) -> str:
    """LDraw colour code string of an integer code (direct colours as 0x2RRGGBB)."""
    return f"0x{colour:07X}" if colour >= 0x2000000 else str(colour)


class _Materials:
    """glTF materials, deduplicated by content, in order of first use."""

    def __init__(self, lib: Library, warnings: list[str]) -> None:
        self.lib = lib
        self.warnings = warnings
        self.items: list[dict[str, Any]] = []
        self._ids: dict[str, int] = {}

    def _mat(self, colour: int) -> Mat:
        m = self.lib.get(_code_str(colour))
        if m is None:
            msg = f"Unknown colour {colour}, drawn as colour 16"
            if msg not in self.warnings:
                self.warnings.append(msg)
            m = self.lib.get("16")
            assert m is not None
        return m

    def _id(self, m: Mat) -> int:
        d = material_json(m)
        key = json.dumps(d, sort_keys=True)
        i = self._ids.get(key)
        if i is None:
            i = len(self.items)
            self.items.append(d)
            self._ids[key] = i
        return i

    def face(self, colour: int) -> int:
        """Material index of a face colour."""
        return self._id(self._mat(colour))

    def edge(self, colour: int) -> int:
        """Material index of the edge material of an edge colour."""
        m = self._mat(colour)
        return self._id(m.edge if m.edge is not None else m)


def _raw_edge_counts(model: Model, library_dir: str | Path) -> dict[int, int]:
    """Edge segments per edge colour before `mesh.edges` deduplicates them (for `lines[i].dups`)."""
    cache = _GeometryCache(library_dir, loader=model.loader)
    pieces_by_part: dict[str, list[tuple[str, list[tuple[str, np.ndarray]]]]] = {}
    counts: dict[int, int] = {}
    for part_idx, colour, *_rest in model.inst:
        name = model.parts[part_idx]
        pieces = pieces_by_part.get(name)
        if pieces is None:
            pieces = [(code, cache.line_groups(n)) for code, _rel, _inv, n in _collect_parts(cache, name)]
            pieces_by_part[name] = pieces
        for inherited_code, lgroups in pieces:
            for raw_code, src in lgroups:
                edge_col = _resolve_edge_colour(cache, raw_code, inherited_code, colour)
                counts[edge_col] = counts.get(edge_col, 0) + len(src)
    for prim_name, colour, *_rest in model.loose:
        for raw_code, src in cache.line_groups(prim_name):
            edge_col = _resolve_edge_colour(cache, raw_code, "16", colour)
            counts[edge_col] = counts.get(edge_col, 0) + len(src)
    return counts


def _group_arrays(g: MeshGroup) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Positions, normals and flat indices of a mesh group, compacted if it has unused vertices."""
    idx = np.asarray(g.indices).reshape(-1).astype(np.int64)
    if len(np.unique(idx)) < len(g.positions):
        used, remap = compact(idx)
        return g.positions[used], g.normals[used], remap.astype(np.int64)
    return g.positions, g.normals, idx


def _index_type(nverts: int) -> tuple[type, int]:
    return (np.uint16, UNSIGNED_SHORT) if nverts < 65535 else (np.uint32, UNSIGNED_INT)


def _pos4(q: np.ndarray) -> np.ndarray:
    """Pad quantised VEC3 int16 positions to 4 shorts per vertex (meshopt needs a stride of 4n)."""
    out = np.zeros((len(q), 4), dtype=np.int16)
    out[:, :3] = q
    return out


def _check_finite(*arrays: np.ndarray) -> None:
    """Refuse coordinates that composed transforms pushed out of the float32 range."""
    if not all(np.isfinite(a).all() for a in arrays):
        raise ValueError("model has coordinates out of range")


def build(
    model: Model,
    library_dir: str | Path,
    *,
    credit: dict[str, Any],
    source_sha256: str,
) -> tuple[bytes, dict[str, Any], Stats]:
    """Build the GLB bytes, the instance table (`extras.bw`) and the Stats of a loaded model."""
    if not model.inst and not model.loose:
        raise ValueError("model has no part instances")
    part_meshes = meshes(model, library_dir)
    edge_groups = edges(model, library_dir)
    loose_groups = loose_meshes(model, library_dir)
    raw_edges = _raw_edge_counts(model, library_dir)
    if model.loader is not None:
        lib = model.loader.lib
    else:
        lib = Library()
        lib.load_config(Path(library_dir) / "LDConfig.ldr")
    mats = _Materials(lib, model.warnings)
    max_step = model.max_step

    batches: dict[tuple[str, int, bool, bool], dict[str, Any]] = {}
    for pos, (part_idx, colour, step, _sub, _place, matrix, mirrored) in enumerate(model.inst):
        inverted = mirrored != bool(m4_det3(matrix) < 0)
        key = (model.parts[part_idx], colour, mirrored, inverted)
        if key not in part_meshes:
            continue
        b = batches.get(key)
        if b is None:
            b = {"part": part_idx, "colour": colour, "mirrored": mirrored, "inst": [], "end_at": {}}
            batches[key] = b
        b["inst"].append(pos)
        b["end_at"][step] = len(b["inst"])

    gw = GlbWriter()
    nodes: list[dict[str, Any]] = []
    gl_meshes: list[dict[str, Any]] = []
    bw_batches: list[dict[str, Any]] = []
    triangles = 0
    for ni, (key, b) in enumerate(batches.items()):
        groups = list(part_meshes[key].groups.items())
        off, scale = node_transform([g.positions for _, g in groups])
        prims = []
        batch_tris = 0
        for colour, g in groups:
            pos_c, nor_c, idx_c = _group_arrays(g)
            qp = quantize_positions(pos_c, off, scale)
            on = encode_oct8(quantize_int16(nor_c.astype(np.float64), NORMAL_BITS))
            idt, idc = _index_type(len(pos_c))
            ai = gw.add("idx_tri", idx_c.astype(idt), "SCALAR", idc, False)
            ap = gw.add("pos", _pos4(qp), "VEC3", SHORT, True, qp.min(axis=0).tolist(), qp.max(axis=0).tolist())
            an = gw.add("nor", on, "VEC3", BYTE, True)
            prims.append({"attributes": {"POSITION": ap, "NORMAL": an}, "mode": 4, "material": mats.face(colour), "indices": ai})
            batch_tris += len(idx_c) // 3
        # The quantisation volume goes into every instance's TRS (gltf-transform's transformBatch).
        tm = np.eye(4, dtype=np.float64)
        tm[:3, 3] = off
        tm[0, 0] = tm[1, 1] = tm[2, 2] = scale
        n_i = len(b["inst"])
        tt = np.zeros((n_i, 3), dtype=np.float32)
        rq = np.zeros((n_i, 4), dtype=np.float32)
        ss = np.zeros((n_i, 3), dtype=np.float32)
        for k, pos in enumerate(b["inst"]):
            t, q, s = m4_decompose(model.inst[pos][5] @ tm)
            tt[k] = t
            rq[k] = q
            ss[k] = s
        _check_finite(tt, rq, ss)
        at = gw.add("inst_t", tt, "VEC3", FLOAT, False)
        ar = gw.add("inst_r", rq, "VEC4", FLOAT, False)
        asc = gw.add("inst_s", ss, "VEC3", FLOAT, False)
        gl_meshes.append({"name": f"part-{ni}", "primitives": prims})
        nodes.append(
            {
                "name": f"batch-{ni}",
                "mesh": len(gl_meshes) - 1,
                "extensions": {
                    "EXT_mesh_gpu_instancing": {"attributes": {"TRANSLATION": at, "ROTATION": ar, "SCALE": asc}}
                },
            }
        )
        bw_batches.append(
            {
                "part": int(b["part"]),
                "colour": int(b["colour"]),
                "mirrored": bool(b["mirrored"]),
                "inst": list(b["inst"]),
                "stepEnd": prefix_ends(b["end_at"], max_step),
            }
        )
        triangles += batch_tris * n_i

    bw_lines: list[dict[str, Any]] = []
    for li, (edge_colour, chunks) in enumerate(edge_groups.items()):
        segs = np.concatenate([s for _, s in chunks], axis=0).astype(np.float32)
        _check_finite(segs)
        end_at: dict[int, int] = {}
        cum = 0
        for step, s in chunks:
            cum += 2 * len(s)
            end_at[step] = cum
        verts = segs.reshape(-1, 3)
        first, remap = first_occurrence_unique(verts)
        pw = verts[first]
        off, scale = node_transform([pw])
        qp = quantize_positions(pw, off, scale)
        idt, idc = _index_type(len(pw))
        ai = gw.add("idx_line", remap.astype(idt), "SCALAR", idc, False)
        ap = gw.add("pos", _pos4(qp), "VEC3", SHORT, True, qp.min(axis=0).tolist(), qp.max(axis=0).tolist())
        gl_meshes.append(
            {
                "name": f"line-{li}",
                "primitives": [
                    {"attributes": {"POSITION": ap}, "mode": 1, "material": mats.edge(edge_colour), "indices": ai}
                ],
            }
        )
        nodes.append(
            {
                "name": f"edge-{li}",
                "extras": {"cond": False},
                "translation": [float(x) for x in off],
                "scale": [scale, scale, scale],
                "mesh": len(gl_meshes) - 1,
            }
        )
        kept = len(segs)
        dups = max(0, raw_edges.get(edge_colour, kept) - kept)
        bw_lines.append({"cond": False, "dups": dups, "stepEnd": prefix_ends(end_at, max_step)})

    bw_loose: list[dict[str, Any]] = []
    for li, (colour, step_chunks) in enumerate(loose_groups.items()):
        end_at = {}
        cum = 0
        for step, g in step_chunks:
            cum += int(g.indices.size)
            end_at[step] = cum
        merged = _merge_material_chunks([(g.positions, g.normals, g.indices) for _, g in step_chunks])
        _check_finite(merged.positions)
        off, scale = node_transform([merged.positions])
        qp = quantize_positions(merged.positions, off, scale)
        on = encode_oct8(quantize_int16(merged.normals.astype(np.float64), NORMAL_BITS))
        idx_flat = merged.indices.reshape(-1)
        triangles += idx_flat.size // 3
        idt, idc = _index_type(len(merged.positions))
        ai = gw.add("idx_tri", idx_flat.astype(idt), "SCALAR", idc, False)
        ap = gw.add("pos", _pos4(qp), "VEC3", SHORT, True, qp.min(axis=0).tolist(), qp.max(axis=0).tolist())
        an = gw.add("nor", on, "VEC3", BYTE, True)
        gl_meshes.append(
            {
                "name": f"loose-{li}",
                "primitives": [
                    {"attributes": {"POSITION": ap, "NORMAL": an}, "mode": 4, "material": mats.face(colour), "indices": ai}
                ],
            }
        )
        nodes.append(
            {
                "name": f"loose-{li}",
                "translation": [float(x) for x in off],
                "scale": [scale, scale, scale],
                "mesh": len(gl_meshes) - 1,
            }
        )
        bw_loose.append({"colour": int(colour), "stepEnd": prefix_ends(end_at, max_step)})

    if not nodes:
        raise ValueError("model has nothing to draw")
    bw: dict[str, Any] = {
        "parts": list(model.parts),
        "subs": list(model.subs),
        "places": [int(p) for p in model.places],
        "maxStep": int(max_step),
        "inst": [
            [int(r[0]), int(r[1]), int(r[2]), int(r[3]), int(r[4]), int(round(float(r[5][1, 3]) * 20))]
            for r in model.inst
        ],
        "batches": bw_batches,
        "lines": bw_lines,
        "loose": bw_loose,
        "credit": credit,
        "source_sha256": source_sha256,
    }
    bw = json.loads(json.dumps(bw, sort_keys=True, allow_nan=False))
    accessors, buffer_views = gw.encode()
    asset: dict[str, Any] = {"generator": f"brickwork.ldraw3d {CONVERTER_VERSION}", "version": "2.0"}
    if credit:
        asset["copyright"] = "; ".join(f"{k}: {v}" for k, v in sorted(credit.items()))
    js = {
        "asset": asset,
        "extensionsUsed": list(EXTENSIONS_USED),
        "extensionsRequired": list(EXTENSIONS_REQUIRED),
        "scene": 0,
        "scenes": [{"name": "AuxScene", "extras": {"bw": bw}, "nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": gl_meshes,
        "materials": mats.items,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [
            {"byteLength": len(gw.bin)},
            {"byteLength": gw.fallback_len, "extensions": {"EXT_meshopt_compression": {"fallback": True}}},
        ],
    }
    stats = Stats(
        instances=len(model.inst),
        batches=len(bw_batches),
        triangles=int(triangles),
        max_step=int(max_step),
        warnings=list(model.warnings),
        converter_version=CONVERTER_VERSION,
    )
    return write_glb(js, gw.bin), bw, stats


def gzip_bytes(data: bytes) -> bytes:
    """Gzip with a fixed header: level 9, mtime 0, no file name."""
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=buf, mtime=0) as f:
        f.write(data)
    return buf.getvalue()


def sidecar_bytes(bw: dict[str, Any]) -> bytes:
    """The `.bw.json` sidecar: the instance table, compact, keys sorted, trailing newline."""
    return (json.dumps(bw, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def _check_name(name: str) -> None:
    if not name or name in (".", "..") or any(c in name for c in "/\\\0"):
        raise ValueError(f"invalid output name: {name!r}")


def _unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _temp_path(out: Path, name: str, suffix: str) -> Path:
    fd, tmp = tempfile.mkstemp(prefix=f".{name}.", suffix=f"{suffix}.tmp", dir=out)
    os.close(fd)
    return Path(tmp)


def _stale_temps(out: Path, name: str) -> list[Path]:
    """Temporary files in `out` left over from an earlier run for `name`."""
    pattern = re.compile(re.escape(f".{name}.") + r"[a-z0-9_]{8}" + r"(?:\.glb|\.glb\.gz|\.bw\.json)(?:\.bak)?\.tmp")
    return [p for p in out.iterdir() if pattern.fullmatch(p.name)]


def _recover_backups(out: Path, name: str) -> None:
    """Restore any missing target from the newest stale typed backup for it."""
    for suffix in (".glb", ".glb.gz", ".bw.json"):
        target = out / f"{name}{suffix}"
        if os.path.lexists(target):
            continue
        pattern = re.compile(re.escape(f".{name}.") + r"[a-z0-9_]{8}" + re.escape(f"{suffix}.bak.tmp"))
        backups = [p for p in out.iterdir() if pattern.fullmatch(p.name)]
        if backups:
            newest = max(backups, key=lambda p: p.lstat().st_mtime_ns)
            os.replace(newest, target)


def _write_temp(out: Path, name: str, suffix: str, data: bytes, temps: list[Path]) -> Path:
    """Write `data` to a new temporary file in `out`, recorded in `temps` for clean-up."""
    tmp = _temp_path(out, name, suffix)
    temps.append(tmp)
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o644)
    return tmp


def _commit(pairs: list[tuple[Path, Path]], out: Path, name: str, temps: list[Path]) -> None:
    """Move every temporary file into place; on failure put back what was there before."""
    done: list[tuple[Path, Optional[Path]]] = []
    try:
        for tmp, target in pairs:
            backup: Optional[Path] = None
            if os.path.lexists(target):
                suffix = target.name[len(name):]
                backup = _temp_path(out, name, f"{suffix}.bak")
                temps.append(backup)
                os.replace(target, backup)
            done.append((target, backup))
            os.replace(tmp, target)
    except BaseException:
        for target, backup in reversed(done):
            try:
                if backup is None:
                    _unlink_quiet(target)
                else:
                    os.replace(backup, target)
            except OSError:
                temps.remove(backup)
        raise


@contextmanager
def _locked(out: Path, name: str) -> Iterator[None]:
    """Hold an exclusive flock on `out/.{name}.lock` for the duration of the block."""
    lock_fd = os.open(out / f".{name}.lock", os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
    finally:
        os.close(lock_fd)


def _install_locked(out: Path, name: str, staged: list[Path], temps: list[Path]) -> None:
    """Recover missing targets, commit `staged` into place, and remove stale temps."""
    targets = [out / f"{name}.glb", out / f"{name}.glb.gz", out / f"{name}.bw.json"]
    _recover_backups(out, name)
    _commit(list(zip(staged, targets)), out, name, temps)
    current = {tmp.name for tmp in temps}
    for stale in _stale_temps(out, name):
        if stale.name not in current:
            _unlink_quiet(stale)


def install_outputs(out_dir: str | Path, name: str, staged: Sequence[Path]) -> None:
    """Install staged `<name>.glb`, `<name>.glb.gz` and `<name>.bw.json` into `out_dir`.

    `staged` must hold those three files in that order on the same filesystem as `out_dir`;
    they are moved into place, not copied. Same guarantees as `convert`'s commit: runs under
    an exclusive lock on `out/.{name}.lock`, restores missing targets from typed stale
    backups before committing, rolls back with typed backups on failure, removes stale
    temporary files after committing, and unlinks only the backups it created. On failure
    `out_dir` is left as it was, but files in `staged` that were already moved may be gone,
    so the caller must stage again.
    """
    _check_name(name)
    out = Path(out_dir)
    if not out.is_dir():
        raise NotADirectoryError(f"output folder does not exist: {out}")
    staged_paths = [Path(p) for p in staged]
    if len(staged_paths) != 3:
        raise ValueError("staged must contain glb, glb.gz and bw.json")
    with _locked(out, name):
        temps: list[Path] = []
        try:
            _install_locked(out, name, staged_paths, temps)
        finally:
            for tmp in temps:
                _unlink_quiet(tmp)


def convert(
    model_path: str | Path,
    library_dir: str | Path,
    out_dir: str | Path,
    name: str,
    *,
    library_release: Optional[str] = None,
    credit: Optional[dict[str, Any]] = None,
) -> Stats:
    """Convert an LDraw model into `<name>.glb`, `<name>.glb.gz` and `<name>.bw.json` in `out_dir`.

    The three files are written to temporary names first and moved into place only when all
    three are complete; on failure the temporary files are removed and `out_dir` is left as it
    was. Missing targets with a typed stale backup from an earlier interrupted run are restored
    before committing, and stale temporary files are removed after committing, so the next
    successful run recovers `out_dir`. The output carries no date, host
    or random value: converting twice gives equal bytes.
    """
    _check_name(name)
    out = Path(out_dir)
    if not out.is_dir():
        raise NotADirectoryError(f"output folder does not exist: {out}")
    if credit is not None and not isinstance(credit, dict):
        raise TypeError("credit must be a dict")
    data = Path(model_path).read_bytes()
    source_sha256 = hashlib.sha256(data).hexdigest()
    bw_credit: dict[str, Any] = dict(credit or {})
    if library_release is not None:
        bw_credit["library_release"] = library_release
    model = load(model_path, library_dir, data=data)
    glb, bw, stats = build(model, library_dir, credit=bw_credit, source_sha256=source_sha256)
    sidecar = sidecar_bytes(bw)
    with _locked(out, name):
        temps: list[Path] = []
        try:
            tmp_glb = _write_temp(out, name, ".glb", glb, temps)
            tmp_gz = _write_temp(out, name, ".glb.gz", gzip_bytes(glb), temps)
            tmp_json = _write_temp(out, name, ".bw.json", sidecar, temps)
            _install_locked(out, name, [tmp_glb, tmp_gz, tmp_json], temps)
        finally:
            for tmp in temps:
                _unlink_quiet(tmp)
    return stats
