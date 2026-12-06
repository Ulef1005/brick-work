"""Tests for brickwork.ldraw3d.meshopt."""

import inspect

import meshoptimizer as mo
import numpy as np
import pytest

from brickwork.ldraw3d import meshopt


def _encode_vertex_buffer(verts: np.ndarray):
    params = [
        p
        for p in inspect.signature(mo.encode_vertex_buffer).parameters.values()
        if p.default is inspect.Parameter.empty
    ]
    if len(params) == 1:
        return mo.encode_vertex_buffer(verts)
    if len(params) == 2:
        return mo.encode_vertex_buffer(verts, verts.strides[0])
    return mo.encode_vertex_buffer(verts, len(verts), verts.strides[0])


def _decode_vertex_buffer(encoded, count: int, size: int, dtype, shape) -> np.ndarray:
    sig = inspect.signature(mo.decode_vertex_buffer)
    args = []
    for p in sig.parameters.values():
        if p.default is not inspect.Parameter.empty:
            continue
        if p.name in ("vertex_count", "count"):
            args.append(count)
        elif p.name in ("vertex_size", "stride", "size"):
            args.append(size)
        else:
            args.append(encoded)
    decoded = mo.decode_vertex_buffer(*args)
    raw = (
        decoded
        if isinstance(decoded, (bytes, bytearray, memoryview))
        else np.ascontiguousarray(decoded)
    )
    return np.frombuffer(raw, dtype=dtype).reshape(shape)


def _encode_index_buffer(indices: np.ndarray):
    sig = inspect.signature(mo.encode_index_buffer)
    args = []
    for p in sig.parameters.values():
        if p.default is not inspect.Parameter.empty:
            continue
        if p.name in ("vertex_count", "num_vertices"):
            args.append(int(indices.max()) + 1)
        elif p.name in ("index_count", "count"):
            args.append(len(indices))
        else:
            args.append(indices)
    return mo.encode_index_buffer(*args)


def _decode_oct8(encoded: np.ndarray) -> np.ndarray:
    """Decode meshopt 8-bit octahedral int8 (n, 4) vectors to float32 unit normals."""
    v = encoded.astype(np.float32)
    x = v[:, 0]
    y = v[:, 1]
    z = v[:, 2] - np.abs(x) - np.abs(y)
    t = np.maximum(-z, 0.0)
    x = np.where(x >= 0.0, x - t, x + t)
    y = np.where(y >= 0.0, y - t, y + t)
    out = np.stack([x, y, z], axis=1)
    norms = np.linalg.norm(out, axis=1, keepdims=True)
    return out / np.where(norms > 0.0, norms, 1.0)


def test_vertex_and_index_buffer_round_trip():
    verts = np.arange(48, dtype=np.float32).reshape(16, 3)
    encoded_verts = _encode_vertex_buffer(verts)
    decoded_verts = _decode_vertex_buffer(
        encoded_verts, len(verts), verts.strides[0], verts.dtype, verts.shape
    )
    np.testing.assert_array_equal(decoded_verts, verts)

    indices = np.array([0, 1, 2, 2, 1, 3, 4, 5, 6, 6, 5, 7], dtype=np.uint32)
    encoded_indices = _encode_index_buffer(indices)

    decoded_u32 = meshopt.decode_indices(encoded_indices, len(indices))
    assert decoded_u32.dtype == np.uint32
    np.testing.assert_array_equal(decoded_u32, indices)

    decoded_u16 = meshopt.decode_indices(encoded_indices, len(indices), index_size=2)
    assert decoded_u16.dtype == np.uint16
    np.testing.assert_array_equal(decoded_u16, indices.astype(np.uint16))


def test_octahedral_filter_round_trip():
    axes = np.array(
        [
            [1.0, 0.0, 0.0],
            [-1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, -1.0, 0.0],
            [0.0, 0.0, 1.0],
            [0.0, 0.0, -1.0],
        ],
        dtype=np.float32,
    )
    rng = np.random.default_rng(1168)
    rand = rng.normal(size=(200, 3)).astype(np.float32)
    rand /= np.linalg.norm(rand, axis=1, keepdims=True)
    normals = np.vstack([axes, rand]).astype(np.float32)

    encoded = meshopt.encode_filter_oct(normals)
    assert encoded.shape == (len(normals), 4)
    assert encoded.dtype == np.int8

    decoded = _decode_oct8(encoded)
    # 8-bit octahedral step is ~2/255 (1/127) in (ox, oy); L1-to-L2 projection
    # near (+-1/sqrt(3), +-1/sqrt(3), +-1/sqrt(3)) amplifies a combined 1/127
    # quantization error by sqrt(3) to ~0.0136, so assert within 0.015.
    max_err = np.max(np.abs(decoded - normals))
    assert max_err < 0.015


def test_missing_c_symbol_raises_pinned_version(monkeypatch):
    class _EmptyLib:
        pass

    monkeypatch.setattr(meshopt, "_molib", _EmptyLib())

    with pytest.raises(RuntimeError, match="0.2.30a0"):
        meshopt.encode_filter_oct(np.zeros((1, 3), dtype=np.float32))

    with pytest.raises(RuntimeError, match="0.2.30a0"):
        meshopt.decode_indices(b"\x00", 3)


def test_index_decoding_refuses_what_it_cannot_decode_safely():
    # whole triangles only: the C decoder writes three indices at a time
    with pytest.raises(ValueError, match="multiple of 3"):
        meshopt.decode_indices(b"\x00", 4)
    # bytes, not values: a wider array would be cast element by element
    with pytest.raises(ValueError, match="uint8"):
        meshopt.decode_indices(np.zeros(8, dtype=np.uint32), 3)
    # an index above 65535 does not wrap silently on the 16-bit path
    big = np.array([0, 1, 70000], dtype=np.uint32)
    encoded = _encode_index_buffer(big)
    np.testing.assert_array_equal(meshopt.decode_indices(encoded, 3), big)
    with pytest.raises(ValueError, match="16 bits"):
        meshopt.decode_indices(encoded, 3, index_size=2)
