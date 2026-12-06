"""Workarounds for meshoptimizer 0.2.30a0 wrapper gaps."""

import ctypes

from meshoptimizer._loader import lib as _molib
import numpy as np


def _lookup_symbol(name: str):
    try:
        return getattr(_molib, name)
    except AttributeError as exc:
        raise RuntimeError(
            f"meshoptimizer C symbol {name!r} is missing; expected meshoptimizer==0.2.30a0"
        ) from exc


def _oct_encoder():
    fn = _lookup_symbol("meshopt_encodeFilterOct")
    fn.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_float),
    ]
    fn.restype = None
    return fn


def _index_decoder():
    fn = _lookup_symbol("meshopt_decodeIndexBuffer")
    fn.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    fn.restype = ctypes.c_int
    return fn


def encode_filter_oct(normals: np.ndarray) -> np.ndarray:
    """Encode (n, 3) float32 unit normals with the 8-bit octahedral filter (int8, stride 4)."""
    f = np.asarray(normals, dtype=np.float32)
    if f.ndim != 2 or f.shape[1] != 3:
        raise ValueError(f"Expected (n, 3) normals array, got shape {f.shape}")
    fn = _oct_encoder()
    n = len(f)
    if n == 0:
        return np.zeros((0, 4), dtype=np.int8)
    pad = np.zeros((n, 4), dtype=np.float32)
    pad[:, :3] = f
    out = np.zeros((n, 4), dtype=np.int8)
    fn(
        out.ctypes.data_as(ctypes.c_void_p),
        n,
        4,
        8,
        pad.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return out


def decode_indices(encoded, count: int, index_size: int = 4) -> np.ndarray:
    """Decode an encoded index buffer via 32-bit C decode, avoiding broken 16-bit wrapper decode."""
    if index_size not in (2, 4):
        raise ValueError(f"index_size must be 2 or 4, got {index_size}")
    if count < 0 or count % 3:
        raise ValueError(f"count must be a non-negative multiple of 3 (whole triangles), got {count}")
    fn = _index_decoder()
    if count == 0:
        return np.empty(0, dtype=np.uint16 if index_size == 2 else np.uint32)
    if isinstance(encoded, np.ndarray) and encoded.dtype != np.uint8:
        raise ValueError(f"encoded must be bytes or a uint8 array, got {encoded.dtype}")
    raw = np.ascontiguousarray(encoded) if isinstance(encoded, np.ndarray) else np.frombuffer(encoded, dtype=np.uint8)
    out = np.empty(count, dtype=np.uint32)
    rc = fn(
        out.ctypes.data_as(ctypes.c_void_p),
        count,
        4,
        raw.ctypes.data_as(ctypes.c_void_p),
        len(raw),
    )
    if rc != 0:
        raise RuntimeError(f"meshopt_decodeIndexBuffer failed with error code {rc}")
    if index_size == 2:
        if out.max(initial=0) > 0xFFFF:
            raise ValueError("an index does not fit in 16 bits; decode with index_size=4")
        return out.astype(np.uint16)
    return out
