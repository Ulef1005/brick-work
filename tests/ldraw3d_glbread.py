"""GLB reader for the converter tests: decodes EXT_meshopt_compression buffer views and accessors.

A port of the B4 spike's `glbread.py`: attribute views with meshoptimizer's vertex decoder (and
its octahedral filter), triangle index views with `decode_indices` of `brickwork.ldraw3d.meshopt`
(the wrapper's 16-bit index decode is broken), line index views with the sequence decoder.
"""

from __future__ import annotations

import json
from pathlib import Path
import struct
from typing import Any, Union

import meshoptimizer as mo
import numpy as np

from brickwork.ldraw3d.meshopt import decode_indices

CT = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}
NC = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class Glb:
    """A parsed GLB: `j` is the JSON chunk, `bin` the BIN chunk."""

    def __init__(self, src: Union[str, Path, bytes]) -> None:
        data = bytes(src) if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
        magic, version, total = struct.unpack_from("<III", data, 0)
        if magic != 0x46546C67 or version != 2 or total != len(data):
            raise ValueError("not a glTF 2.0 binary file")
        jlen, jtype = struct.unpack_from("<II", data, 12)
        if jtype != 0x4E4F534A:
            raise ValueError("first chunk is not JSON")
        self.j: dict[str, Any] = json.loads(data[20 : 20 + jlen])
        o = 20 + jlen
        self.bin = b""
        if o < len(data):
            blen, btype = struct.unpack_from("<II", data, o)
            if btype != 0x004E4942:
                raise ValueError("second chunk is not BIN")
            self.bin = data[o + 8 : o + 8 + blen]
        self._views: dict[int, bytes] = {}
        self._cache: dict[tuple[int, bool], np.ndarray] = {}

    def view(self, i: int) -> bytes:
        """Decoded bytes of buffer view `i`."""
        v = self._views.get(i)
        if v is not None:
            return v
        bv = self.j["bufferViews"][i]
        ext = bv.get("extensions", {}).get("EXT_meshopt_compression")
        if ext:
            src = self.bin[ext["byteOffset"] : ext["byteOffset"] + ext["byteLength"]]
            n, st, mode = ext["count"], ext["byteStride"], ext["mode"]
            if mode == "ATTRIBUTES":
                out = mo.decode_vertex_buffer(n, st, src, dtype=np.dtype((np.void, st)))
                raw = np.frombuffer(out.tobytes(), dtype=np.uint8)
                flt = ext.get("filter")
                if flt == "OCTAHEDRAL":
                    raw = mo.decode_filter_oct(raw.copy(), n, st)
                elif flt == "QUATERNION":
                    raw = mo.decode_filter_quat(raw.copy(), n, st)
                elif flt == "EXPONENTIAL":
                    raw = mo.decode_filter_exp(raw.copy(), n, st)
                v = np.asarray(raw).tobytes()
            elif mode == "TRIANGLES":
                idx = decode_indices(src, n, 4)
                v = idx.astype(np.uint16 if st == 2 else np.uint32).tobytes()
            else:
                idx = np.asarray(mo.decode_index_sequence(n, 4, src))
                v = idx.astype(np.uint16 if st == 2 else np.uint32).tobytes()
        else:
            bo = bv.get("byteOffset", 0)
            v = self.bin[bo : bo + bv["byteLength"]]
        self._views[i] = v
        return v

    def acc(self, i: int, deq: bool = True) -> np.ndarray:
        """Accessor `i` as an array ((count,) for indices, (count, n) otherwise), dequantised if normalised."""
        key = (i, deq)
        a = self._cache.get(key)
        if a is not None:
            return a
        d = self.j["accessors"][i]
        bv = self.j["bufferViews"][d["bufferView"]]
        raw = self.view(d["bufferView"])
        nc = NC[d["type"]]
        dt = np.dtype(CT[d["componentType"]])
        ext = bv.get("extensions", {}).get("EXT_meshopt_compression", {})
        stride = ext.get("byteStride") or bv.get("byteStride") or nc * dt.itemsize
        off = d.get("byteOffset", 0)
        n = d["count"]
        if ext.get("mode") in ("TRIANGLES", "INDICES") or bv.get("target") == 34963:
            a = np.frombuffer(raw, dtype=dt, count=n, offset=off)
        else:
            buf = np.frombuffer(raw, dtype=np.uint8)
            rows = buf[off : off + n * stride].reshape(n, stride)
            a = np.ascontiguousarray(rows[:, : nc * dt.itemsize]).view(dt).reshape(n, nc)
        if deq and d.get("normalized"):
            if dt == np.int16:
                a = np.maximum(a / 32767.0, -1.0)
            elif dt == np.int8:
                a = np.maximum(a / 127.0, -1.0)
            elif dt == np.uint16:
                a = a / 65535.0
            elif dt == np.uint8:
                a = a / 255.0
        self._cache[key] = a
        return a

    def instances(self, node: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """TRANSLATION, ROTATION and SCALE accessors of an EXT_mesh_gpu_instancing node."""
        attrs = self.j["nodes"][node]["extensions"]["EXT_mesh_gpu_instancing"]["attributes"]
        return self.acc(attrs["TRANSLATION"]), self.acc(attrs["ROTATION"]), self.acc(attrs["SCALE"])
