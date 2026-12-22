"""LDraw model loader producing an ordered instance table."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import os
from pathlib import Path
import re
from typing import Callable, Optional

import numpy as np

from .colour import Library, clean_text, read_ldraw_text

MAX_NODES = 5_000_000
MAX_DEPTH = 64
# Largest allowed |cos| of the angle between two columns of a type-1 matrix's 3x3: rotations rounded to 2 decimals reach 0.015, a shear of 0.02 or more is over it.
SHEAR_TOLERANCE = 2e-2
# Largest allowed magnitude of a number on a type-1 to type-4 line, in LDraw units: far beyond any model, well inside float32.
MAX_COORDINATE = 1e7


def _sheared(m: np.ndarray) -> bool:
    """Return True when any pair of columns of m[:3, :3] exceeds SHEAR_TOLERANCE."""
    cols = [m[:3, i] for i in range(3)]
    norms = [float(np.linalg.norm(c)) for c in cols]
    for i in range(3):
        for j in range(i + 1, 3):
            if abs(float(cols[i] @ cols[j])) > SHEAR_TOLERANCE * norms[i] * norms[j]:
                return True
    return False


def m4_det3(m: np.ndarray) -> float:
    """Return the determinant of the upper-left 3x3 of a 4x4 matrix."""
    a, b, c = float(m[0, 0]), float(m[0, 1]), float(m[0, 2])
    d, e, f = float(m[1, 0]), float(m[1, 1]), float(m[1, 2])
    g, h, i = float(m[2, 0]), float(m[2, 1]), float(m[2, 2])
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def m4_decompose(
    m: np.ndarray,
) -> tuple[tuple[float, float, float], tuple[float, float, float, float], tuple[float, float, float]]:
    """Decompose a row-major 4x4 matrix into (translation, quaternion_xyzw, scale)."""
    sx = math.sqrt(m[0, 0] * m[0, 0] + m[1, 0] * m[1, 0] + m[2, 0] * m[2, 0])
    sy = math.sqrt(m[0, 1] * m[0, 1] + m[1, 1] * m[1, 1] + m[2, 1] * m[2, 1])
    sz = math.sqrt(m[0, 2] * m[0, 2] + m[1, 2] * m[1, 2] + m[2, 2] * m[2, 2])
    if m4_det3(m) < 0:
        sx = -sx
    t = (float(m[0, 3]), float(m[1, 3]), float(m[2, 3]))
    isx, isy, isz = 1.0 / sx, 1.0 / sy, 1.0 / sz
    m11, m21, m31 = m[0, 0] * isx, m[1, 0] * isx, m[2, 0] * isx
    m12, m22, m32 = m[0, 1] * isy, m[1, 1] * isy, m[2, 1] * isy
    m13, m23, m33 = m[0, 2] * isz, m[1, 2] * isz, m[2, 2] * isz
    tr = m11 + m22 + m33
    if tr > 0:
        s = 0.5 / math.sqrt(tr + 1.0)
        w = 0.25 / s
        x = (m32 - m23) * s
        y = (m13 - m31) * s
        z = (m21 - m12) * s
    elif m11 > m22 and m11 > m33:
        s = 2.0 * math.sqrt(1.0 + m11 - m22 - m33)
        w = (m32 - m23) / s
        x = 0.25 * s
        y = (m12 + m21) / s
        z = (m13 + m31) / s
    elif m22 > m33:
        s = 2.0 * math.sqrt(1.0 + m22 - m11 - m33)
        w = (m13 - m31) / s
        x = (m12 + m21) / s
        y = 0.25 * s
        z = (m23 + m32) / s
    else:
        s = 2.0 * math.sqrt(1.0 + m33 - m11 - m22)
        w = (m21 - m12) / s
        x = (m13 + m31) / s
        y = (m23 + m32) / s
        z = 0.25 * s
    return t, (float(x), float(y), float(z), float(w)), (float(sx), float(sy), float(sz))


def m4_compose(
    t: tuple[float, float, float],
    q: tuple[float, float, float, float],
    s: tuple[float, float, float],
) -> np.ndarray:
    """Compose (translation, quaternion_xyzw, scale) into a row-major 4x4 numpy array."""
    x, y, z, w = q
    x2, y2, z2 = x + x, y + y, z + z
    xx, xy, xz = x * x2, x * y2, x * z2
    yy, yz, zz = y * y2, y * z2, z * z2
    wx, wy, wz = w * x2, w * y2, w * z2
    sx, sy, sz = s
    m = np.eye(4, dtype=np.float64)
    m[0, 0] = (1.0 - (yy + zz)) * sx
    m[1, 0] = (xy + wz) * sx
    m[2, 0] = (xz - wy) * sx
    m[0, 1] = (xy - wz) * sy
    m[1, 1] = (1.0 - (xx + zz)) * sy
    m[2, 1] = (yz + wx) * sy
    m[0, 2] = (xz + wy) * sz
    m[1, 2] = (yz - wx) * sz
    m[2, 2] = (1.0 - (xx + yy)) * sz
    m[0, 3], m[1, 3], m[2, 3] = t
    return m


def gt_decompose(
    m: list[float],
) -> tuple[tuple[float, float, float], tuple[float, float, float, float], tuple[float, float, float]]:
    """Decompose a column-major 16-element matrix into (translation, quaternion_xyzw, scale)."""
    sx = math.sqrt(m[0] * m[0] + m[1] * m[1] + m[2] * m[2])
    sy = math.sqrt(m[4] * m[4] + m[5] * m[5] + m[6] * m[6])
    sz = math.sqrt(m[8] * m[8] + m[9] * m[9] + m[10] * m[10])
    a00, a01, a02, a03, a10, a11, a12, a13, a20, a21, a22, a23, a30, a31, a32, a33 = m
    b0 = a00 * a11 - a01 * a10
    b1 = a00 * a12 - a02 * a10
    b2 = a01 * a12 - a02 * a11
    b3 = a20 * a31 - a21 * a30
    b4 = a20 * a32 - a22 * a30
    b5 = a21 * a32 - a22 * a31
    b6 = a00 * b5 - a01 * b4 + a02 * b3
    b7 = a10 * b5 - a11 * b4 + a12 * b3
    b8 = a20 * b2 - a21 * b1 + a22 * b0
    b9 = a30 * b2 - a31 * b1 + a32 * b0
    det = a13 * b6 - a03 * b7 + a33 * b8 - a23 * b9
    if det < 0:
        sx = -sx
    t = (m[12], m[13], m[14])
    isx, isy, isz = 1.0 / sx, 1.0 / sy, 1.0 / sz
    n = list(m)
    n[0] *= isx; n[1] *= isx; n[2] *= isx
    n[4] *= isy; n[5] *= isy; n[6] *= isy
    n[8] *= isz; n[9] *= isz; n[10] *= isz
    s1 = math.sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2])
    s2 = math.sqrt(n[4] * n[4] + n[5] * n[5] + n[6] * n[6])
    s3 = math.sqrt(n[8] * n[8] + n[9] * n[9] + n[10] * n[10])
    is1, is2, is3 = 1.0 / s1, 1.0 / s2, 1.0 / s3
    sm11, sm12, sm13 = n[0] * is1, n[1] * is2, n[2] * is3
    sm21, sm22, sm23 = n[4] * is1, n[5] * is2, n[6] * is3
    sm31, sm32, sm33 = n[8] * is1, n[9] * is2, n[10] * is3
    trace = sm11 + sm22 + sm33
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2.0
        w, x, y, z = 0.25 * s, (sm23 - sm32) / s, (sm31 - sm13) / s, (sm12 - sm21) / s
    elif sm11 > sm22 and sm11 > sm33:
        s = math.sqrt(1.0 + sm11 - sm22 - sm33) * 2.0
        w, x, y, z = (sm23 - sm32) / s, 0.25 * s, (sm12 + sm21) / s, (sm31 + sm13) / s
    elif sm22 > sm33:
        s = math.sqrt(1.0 + sm22 - sm11 - sm33) * 2.0
        w, x, y, z = (sm31 - sm13) / s, (sm12 + sm21) / s, 0.25 * s, (sm23 + sm32) / s
    else:
        s = math.sqrt(1.0 + sm33 - sm11 - sm22) * 2.0
        w, x, y, z = (sm12 - sm21) / s, (sm31 + sm13) / s, (sm23 + sm32) / s, 0.25 * s
    return t, (x, y, z, w), (sx, sy, sz)


def gt_compose(
    t: tuple[float, float, float],
    q: tuple[float, float, float, float],
    s: tuple[float, float, float],
) -> list[float]:
    """Compose (translation, quaternion_xyzw, scale) into a column-major 16-element list."""
    x, y, z, w = q
    x2, y2, z2 = x + x, y + y, z + z
    xx, xy, xz = x * x2, x * y2, x * z2
    yy, yz, zz = y * y2, y * z2, z * z2
    wx, wy, wz = w * x2, w * y2, w * z2
    sx, sy, sz = s
    return [
        (1.0 - (yy + zz)) * sx, (xy + wz) * sx, (xz - wy) * sx, 0.0,
        (xy - wz) * sy, (1.0 - (xx + zz)) * sy, (yz + wx) * sy, 0.0,
        (xz + wy) * sz, (yz - wx) * sz, (1.0 - (xx + yy)) * sz, 0.0,
        t[0], t[1], t[2], 1.0,
    ]


def gl_mul(a: list[float], b: list[float]) -> list[float]:
    """Multiply two column-major 16-element 4x4 matrices."""
    a00, a01, a02, a03, a10, a11, a12, a13, a20, a21, a22, a23, a30, a31, a32, a33 = a
    out = [0.0] * 16
    for c in range(4):
        b0, b1, b2, b3 = b[c * 4], b[c * 4 + 1], b[c * 4 + 2], b[c * 4 + 3]
        out[c * 4] = b0 * a00 + b1 * a10 + b2 * a20 + b3 * a30
        out[c * 4 + 1] = b0 * a01 + b1 * a11 + b2 * a21 + b3 * a31
        out[c * 4 + 2] = b0 * a02 + b1 * a12 + b2 * a22 + b3 * a32
        out[c * 4 + 3] = b0 * a03 + b1 * a13 + b2 * a23 + b3 * a33
    return out


def colmajor(m: np.ndarray) -> list[float]:
    """Convert a row-major 4x4 numpy array to a column-major 16-element list."""
    return [float(m[r, c]) for c in range(4) for r in range(4)]


def rowmajor(m: list[float]) -> np.ndarray:
    """Convert a column-major 16-element list to a row-major 4x4 numpy float64 array."""
    return np.array(m, dtype=np.float64).reshape(4, 4).T.copy()


def gt_local(m: np.ndarray) -> list[float]:
    """Round-trip a row-major 4x4 matrix through TRS decomposition into column-major form."""
    if np.array_equal(m, np.eye(4)):
        return gt_compose((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0))
    t, q, s = gt_decompose(colmajor(m))
    return gt_compose(t, q, s)


def root_matrix() -> np.ndarray:
    """Build the LDraw root transform (rotate X by PI, scale by 0.05)."""
    c = math.cos(math.pi / 2.0)
    s = math.sin(math.pi / 2.0)
    return m4_compose((0.0, 0.0, 0.0), (s, 0.0, 0.0, c), (0.05, 0.05, 0.05))


class Sub:
    """A type-1 sub-object reference inside a parsed LDraw file."""

    __slots__ = ("code", "M", "name", "step", "inverted")

    def __init__(
        self,
        code: str,
        matrix: np.ndarray,
        name: str,
        step: bool,
        inverted: bool = False,
    ) -> None:
        self.code = code
        self.M = matrix
        self.name = name
        self.step = step
        self.inverted = inverted


class Parsed:
    """Parsed metadata, sub-objects, faces, and edge lines for one LDraw file."""

    __slots__ = ("type", "has_org", "subs", "name", "fcodes", "fnv", "fv", "lcodes", "lv")

    def __init__(self, file_name: Optional[str]) -> None:
        self.type = "Model"
        self.has_org = False
        self.subs: list[Sub] = []
        self.name = file_name
        self.fcodes: list[str] = []
        self.fnv: list[int] = []
        self.fv: np.ndarray = np.zeros((0, 4, 3), dtype=np.float64)
        self.lcodes: list[str] = []
        self.lv: np.ndarray = np.zeros((0, 2, 3), dtype=np.float64)


def is_primitive_type(ldraw_type: Optional[str]) -> bool:
    """Return True when the !LDRAW_ORG type represents a primitive or subpart."""
    return re.search(r"primitive", ldraw_type or "", re.I) is not None or ldraw_type == "Subpart"


def is_model_type(ldraw_type: Optional[str]) -> bool:
    """Return True when the !LDRAW_ORG type represents a model or sub-model."""
    return re.search(r"model$", ldraw_type or "", re.I) is not None


def _validate_file_name(name: str) -> None:
    if " > " in name:
        raise ValueError(f"LDraw file name must not contain ' > ': {name!r}")


def normalize_sub_name(name: str) -> str:
    """Normalize an LDraw subobject or part name for registration and lookup."""
    norm = name.strip().replace("\\", "/").lower()
    if norm.startswith("s/"):
        return "parts/" + norm
    if norm.startswith("48/"):
        return "p/" + norm
    return norm


_normalize_sub_name = normalize_sub_name


def _sanitize_library_warning(msg: str, library_dir: Path) -> str:
    """Replace absolute library directory paths in a warning with library-relative paths."""
    for base in sorted({library_dir, library_dir.resolve()}, key=lambda p: len(str(p)), reverse=True):
        for variant in sorted({str(base), base.as_posix()}, key=len, reverse=True):
            prefix_str = variant.rstrip("/\\")
            if not prefix_str:
                continue
            pattern = re.compile(rf"(?<![\w./\\:-]){re.escape(prefix_str)}[\\/]+")

            def _repl(match: re.Match[str], _base: Path = base) -> str:
                return "" if Path(match.group(0).rstrip("/\\")) == _base else match.group(0)

            msg = pattern.sub(_repl, msg)
    return msg


def _parse_geom_line(
    line: str,
    line_type: str,
    n_floats: int,
    display_name: str,
    line_no: int,
    warnings: Optional[list[str]],
) -> Optional[tuple[str, list[float]]]:
    """Parse colour code and coordinate floats for a type 2, 3, or 4 LDraw line."""
    toks = re.split(r"[ \t]+", line)
    expected = 2 + n_floats
    if len(toks) < expected:
        if warnings is not None:
            warnings.append(
                f"{display_name}:{line_no}: malformed type-{line_type} line (expected {expected - 1} fields), skipping"
            )
        return None
    try:
        colour_to_int(toks[1])
        coords = [float(x) for x in toks[2:expected]]
    except (ValueError, OverflowError):
        if warnings is not None:
            warnings.append(
                f"{display_name}:{line_no}: malformed type-{line_type} line (invalid number), skipping"
            )
        return None
    if not all(math.isfinite(x) for x in coords):
        if warnings is not None:
            warnings.append(
                f"{display_name}:{line_no}: malformed type-{line_type} line (non-finite number), skipping"
            )
        return None
    if any(abs(x) > MAX_COORDINATE for x in coords):
        if warnings is not None:
            warnings.append(
                f"{display_name}:{line_no}: malformed type-{line_type} line (number out of range), skipping"
            )
        return None
    return toks[1], coords


def parse_text(
    text: str,
    file_name: Optional[str],
    store: Callable[[str, list[str]], None],
    warnings: Optional[list[str]] = None,
    *,
    line_offset: int = 0,
    loc_name: Optional[str] = None,
    store_block: Optional[Callable[[str, list[str], int], None]] = None,
) -> Parsed:
    """Parse LDraw text into a Parsed object, forwarding embedded 0 FILE blocks to store."""
    if file_name is not None:
        _validate_file_name(file_name)
    parsed = Parsed(file_name)
    text = clean_text(text)
    display_name = loc_name or file_name or "<unknown>"
    embedded = False
    seen_file = False
    has_content = False
    cur_name: Optional[str] = None
    cur_text: list[str] = []
    cur_start_line = 1
    step = False
    cert = False
    ccw = True
    inv = False
    cull = True
    fcodes: list[str] = []
    fnv: list[int] = []
    fv: list[list[list[float]]] = []
    lcodes: list[str] = []
    lv: list[list[float]] = []
    for line_no, line in enumerate(text.split("\n"), start=1 + line_offset):
        if embedded:
            stripped = line.lstrip(" \t")
            file_match = re.match(r"^0[ \t]+FILE(?:[ \t]+(.*))?$", stripped)
            if file_match is not None:
                assert cur_name is not None
                if store_block is not None:
                    store_block(cur_name, cur_text, cur_start_line)
                else:
                    store(cur_name, cur_text)
                cur_name = (file_match.group(1) or "").strip()
                _validate_file_name(cur_name)
                cur_text = []
                cur_start_line = line_no + 1
            else:
                cur_text.append(line)
            continue
        if not line:
            continue
        s = line.strip(" \t")
        if not s:
            continue
        lt = re.split(r"[ \t]+", s, maxsplit=1)[0]
        if lt == "0":
            toks = re.split(r"[ \t]+", s, maxsplit=2)
            meta = toks[1] if len(toks) > 1 else ""
            rest = toks[2] if len(toks) > 2 else ""
            if meta == "!LDRAW_ORG":
                parsed.has_org = True
                if rest:
                    parsed.type = re.split(r"[ \t]+", rest)[0]
            elif meta == "FILE":
                fname = rest.strip()
                _validate_file_name(fname)
                if not seen_file and not has_content:
                    seen_file = True
                    parsed.name = fname
                else:
                    embedded = True
                    cur_name = fname
                    cur_text = []
                    cur_start_line = line_no + 1
            elif meta == "BFC":
                for tok in re.split(r"[ \t]+", rest) if rest else []:
                    if not tok:
                        continue
                    if tok == "CERTIFY":
                        cert = True
                        ccw = True
                    elif tok == "NOCERTIFY":
                        cert = False
                        ccw = True
                    elif tok == "CW":
                        ccw = False
                    elif tok == "CCW":
                        ccw = True
                    elif tok == "INVERTNEXT":
                        inv = True
                    elif tok == "CLIP":
                        cull = True
                    elif tok == "NOCLIP":
                        cull = False
                    elif warnings is not None:
                        warnings.append(f"{display_name}:{line_no}: unknown BFC token {tok!r}")
            elif meta in ("STEP", "ROTSTEP"):
                step = True
        elif lt == "1":
            cur_inv = inv
            inv = False
            toks = re.split(r"[ \t]+", s, maxsplit=14)
            if len(toks) < 15 or not toks[14].strip():
                if warnings is not None:
                    warnings.append(
                        f"{display_name}:{line_no}: malformed type-1 line (expected 14 fields and file name), skipping"
                    )
                continue
            try:
                colour_to_int(toks[1])
                v = [float(x) for x in toks[2:14]]
            except (ValueError, OverflowError):
                if warnings is not None:
                    warnings.append(
                        f"{display_name}:{line_no}: malformed type-1 line (invalid number), skipping"
                    )
                continue
            if not all(math.isfinite(x) for x in v):
                if warnings is not None:
                    warnings.append(
                        f"{display_name}:{line_no}: malformed type-1 line (non-finite number), skipping"
                    )
                continue
            matrix = np.array(
                [
                    [v[3], v[4], v[5], v[0]],
                    [v[6], v[7], v[8], v[1]],
                    [v[9], v[10], v[11], v[2]],
                    [0.0, 0.0, 0.0, 1.0],
                ],
                dtype=np.float64,
            )
            sx = math.sqrt(v[3] * v[3] + v[6] * v[6] + v[9] * v[9])
            sy = math.sqrt(v[4] * v[4] + v[7] * v[7] + v[10] * v[10])
            sz = math.sqrt(v[5] * v[5] + v[8] * v[8] + v[11] * v[11])
            det = m4_det3(matrix)
            if (
                sx == 0.0
                or sy == 0.0
                or sz == 0.0
                or not math.isfinite(det)
                or abs(det) <= 1e-12 * sx * sy * sz
            ):
                if warnings is not None:
                    warnings.append(
                        f"{display_name}:{line_no}: zero-determinant matrix on type-1 line, skipping"
                    )
                continue
            # After the determinant check, so an overflowing matrix is still reported as such.
            if any(abs(x) > MAX_COORDINATE for x in v):
                if warnings is not None:
                    warnings.append(
                        f"{display_name}:{line_no}: malformed type-1 line (number out of range), skipping"
                    )
                continue
            raw_name = toks[14].strip()
            _validate_file_name(raw_name)
            parsed.subs.append(
                Sub(toks[1], matrix, normalize_sub_name(raw_name), step, cur_inv)
            )
            step = False
            has_content = True
        elif lt == "2":
            has_content = True
            geom = _parse_geom_line(s, lt, 6, display_name, line_no, warnings)
            if geom is None:
                continue
            lcodes.append(geom[0])
            lv.append(geom[1])
        elif lt in ("3", "4"):
            has_content = True
            n_verts = 3 if lt == "3" else 4
            geom = _parse_geom_line(s, lt, 3 * n_verts, display_name, line_no, warnings)
            if geom is None:
                continue
            code, coords = geom
            vs = [coords[3 * k : 3 * k + 3] for k in range(n_verts)]
            double_sided = (not cert) or (not cull)
            if not ccw:
                vs = vs[::-1]
            fcodes.append(code)
            fnv.append(n_verts)
            fv.append(vs)
            if double_sided:
                fcodes.append(code)
                fnv.append(n_verts)
                fv.append(vs[::-1])
        elif lt == "5":
            has_content = True
        else:
            if warnings is not None:
                warnings.append(f"{display_name}:{line_no}: unknown line type {lt!r}, skipping")
    if embedded and cur_name is not None:
        if store_block is not None:
            store_block(cur_name, cur_text, cur_start_line)
        else:
            store(cur_name, cur_text)
    parsed.fcodes = fcodes
    parsed.fnv = fnv
    fv_arr = np.zeros((len(fcodes), 4, 3), dtype=np.float64)
    for i, verts in enumerate(fv):
        fv_arr[i, : len(verts)] = verts
    parsed.fv = fv_arr
    parsed.lcodes = lcodes
    parsed.lv = (
        np.array(lv, dtype=np.float64).reshape(-1, 2, 3)
        if lv
        else np.zeros((0, 2, 3), dtype=np.float64)
    )
    return parsed


class Loader:
    """LDraw library index, MPD file cache, and LDConfig loader."""

    def __init__(self, library_dir: str | Path) -> None:
        self.library_dir = Path(library_dir)
        self.lib = Library()
        self.lib.load_config(self.library_dir / "LDConfig.ldr")
        self.cache: dict[str, Parsed] = {}
        self.missing: set[str] = set()
        self.warnings: list[str] = [
            _sanitize_library_warning(w, self.library_dir) for w in self.lib.warnings
        ]
        self.index: dict[str, str] = {}
        for base in ("parts", "p", "models"):
            base_dir = self.library_dir / base
            if not base_dir.is_dir():
                continue
            for dp, _, fns in os.walk(base_dir):
                for fn in fns:
                    rel = Path(dp, fn).relative_to(self.library_dir).as_posix()
                    self.index[rel.replace("\\", "/").lower()] = rel

    def fetch_path(self, name: str) -> str:
        """Locate an LDraw file inside the library using LDrawLoader search order."""
        raw = name.strip().replace("\\", "/").lower()
        key = normalize_sub_name(name)
        candidates = [f"parts/{key}", f"p/{key}", f"models/{key}", key]
        if key.startswith(("p/48/", "p/8/")):
            candidates.append(f"parts/{key[2:]}")
        elif raw.startswith(("48/", "8/")):
            candidates.append(f"parts/{raw}")
            candidates.append(f"p/{raw}")
        for candidate in candidates:
            if candidate in self.index:
                return self.index[candidate]
        raise FileNotFoundError(f'Subobject "{name}" could not be loaded')

    def set_model_text(self, text: str, file_name: Optional[str] = None) -> Parsed:
        """Parse the main model text and register embedded 0 FILE blocks in the cache."""
        loc = Path(file_name).name if file_name and os.path.isabs(file_name) else file_name

        def store_block(name: str, lines: list[str], start_line: int) -> None:
            self.set_data(
                name,
                "\n".join(lines) + "\n",
                line_offset=start_line - 1,
                loc_name=loc,
            )

        return parse_text(
            text,
            loc,
            lambda _a, _b: None,
            warnings=self.warnings,
            loc_name=loc,
            store_block=store_block,
        )

    def set_data(
        self,
        name: str,
        text: str,
        *,
        line_offset: int = 0,
        loc_name: Optional[str] = None,
    ) -> None:
        """Parse and cache an embedded sub-model or part block."""
        norm = normalize_sub_name(name)
        _validate_file_name(norm)
        parsed = parse_text(
            text,
            norm,
            lambda _a, _b: None,
            warnings=self.warnings,
            line_offset=line_offset,
            loc_name=loc_name,
        )
        # A headerless block of plain geometry is a part; left as a model it would not be drawn.
        if parsed.fcodes and not parsed.subs and not parsed.has_org:
            parsed.type = "Part"
        self.cache[norm] = parsed

    def get(self, name: str) -> Optional[Parsed]:
        """Fetch and parse an LDraw subobject, returning None and warning if missing."""
        key = normalize_sub_name(name)
        if key in self.missing:
            return None
        parsed = self.cache.get(key)
        if parsed is not None:
            return parsed
        try:
            rel_path = self.fetch_path(key)
            text = read_ldraw_text(self.library_dir / rel_path)
        except FileNotFoundError:
            self.missing.add(key)
            self.warnings.append(f"Missing part file: {name}")
            return None
        except OSError as exc:
            self.missing.add(key)
            detail = exc.strerror or type(exc).__name__
            self.warnings.append(f"Unreadable part file: {rel_path} ({detail})")
            return None
        parsed = parse_text(text, name, lambda _a, _b: None, warnings=self.warnings, loc_name=rel_path)
        self.cache[key] = parsed
        return parsed


class Node:
    """Scene-graph node for a non-primitive LDraw subobject."""

    __slots__ = (
        "name",
        "type",
        "code",
        "start",
        "inverted",
        "M",
        "L",
        "children",
        "parent",
        "file",
        "step",
        "is_model",
        "loose",
        "loose_at",
        "loose_steps",
    )

    def __init__(self) -> None:
        self.children: list[Node] = []
        self.parent: Optional[Node] = None
        self.name = ""
        self.type = "Model"
        self.code: Optional[str] = None
        self.start = False
        self.inverted = False
        self.M = np.eye(4, dtype=np.float64)
        self.L: list[float] = []
        self.file: Optional[str] = None
        self.step = 0
        self.is_model = True
        self.loose: list[Sub] = []
        self.loose_at: list[int] = []
        self.loose_steps: list[int] = []


def _depth_error(chain: list[str]) -> ValueError:
    """Build a ValueError describing a sub-model chain exceeding MAX_DEPTH."""
    path = (
        " > ".join(chain[:3] + ["..."] + chain[-3:])
        if len(chain) > 6
        else " > ".join(chain)
    )
    return ValueError(f"sub-model nesting deeper than {MAX_DEPTH}: {path}")


def build_tree(loader: Loader, main_parsed: Parsed) -> Node:
    """Build the hierarchy of non-primitive groups in subobject order."""
    nodes = 0
    root_key = normalize_sub_name(main_parsed.name) if main_parsed.name else None
    warned_geometry: set[Parsed] = set()

    def build(
        parsed: Parsed,
        fname: Optional[str],
        sub: Optional[Sub],
        parent: Optional[Node],
        stack: list[str],
        depth: int,
    ) -> Node:
        nonlocal nodes
        if depth > MAX_DEPTH:
            raise _depth_error(stack)
        nodes += 1
        if nodes > MAX_NODES:
            raise ValueError(f"Model exceeds MAX_NODES cap ({MAX_NODES})")
        node = Node()
        node.parent = parent
        node.file = fname
        node.type = parsed.type
        node.name = sub.name if sub is not None else ""
        node.code = sub.code if sub is not None else None
        node.start = bool(sub.step) if sub is not None else False
        node.inverted = bool(sub.inverted) if sub is not None else False
        if sub is not None:
            t, q, s = m4_decompose(sub.M)
            node.M = m4_compose(t, q, s)
        else:
            node.M = np.eye(4, dtype=np.float64)
        node.L = gt_local(node.M)
        node.is_model = is_model_type(parsed.type)
        if node.is_model and (parsed.fcodes or parsed.lcodes) and parsed not in warned_geometry:
            warned_geometry.add(parsed)
            display = fname if sub is not None else parsed.name
            loader.warnings.append(f"{display}: faces or lines written directly in a model are not drawn")
        pending_step = False
        for sub_ref in parsed.subs:
            child_key = normalize_sub_name(sub_ref.name)
            if child_key in stack:
                idx = stack.index(child_key)
                cycle = " > ".join(stack[idx:] + [child_key])
                raise ValueError(f"sub-model cycle: {cycle}")
            child_parsed = loader.get(sub_ref.name)
            if child_parsed is None:
                pending_step = pending_step or sub_ref.step
                continue
            if is_primitive_type(child_parsed.type):
                if node.is_model:
                    nodes += 1                      # counted here too, so the stored references stay under the cap
                    if nodes > MAX_NODES:
                        raise ValueError(f"Model exceeds MAX_NODES cap ({MAX_NODES})")
                    if pending_step and not sub_ref.step:
                        sub_ref = Sub(sub_ref.code, sub_ref.M, sub_ref.name, True, sub_ref.inverted)
                    pending_step = False
                    node.loose.append(sub_ref)
                    node.loose_at.append(len(node.children))
                continue
            if _sheared(sub_ref.M):
                loader.warnings.append(f"{sub_ref.name}: sheared matrix on type-1 line, skipping")
                pending_step = pending_step or sub_ref.step
                continue
            child = build(child_parsed, sub_ref.name, sub_ref, node, stack + [child_key], depth + 1)
            if pending_step:
                child.start = True
                pending_step = False
            node.children.append(child)
        return node

    initial_stack = [root_key] if root_key is not None else []
    return build(main_parsed, None, None, None, initial_stack, 0)


def compute_steps(root: Node) -> int:
    """Assign global pre-order building step numbers and return total step count."""
    step = 0
    stack: list[Node | tuple[Node, int]] = [root]
    while stack:
        item = stack.pop()
        if isinstance(item, Node):
            if item.start:
                step += 1
            item.step = step
            item.loose_steps = [0] * len(item.loose)
            seq: list[Node | tuple[Node, int]] = []
            k = 0
            for i, child in enumerate(item.children):
                while k < len(item.loose) and item.loose_at[k] <= i:
                    seq.append((item, k))
                    k += 1
                seq.append(child)
            while k < len(item.loose):
                seq.append((item, k))
                k += 1
            stack.extend(reversed(seq))
        else:
            node, k = item
            if node.loose[k].step:
                step += 1
            node.loose_steps[k] = step
    return step + 1


def _resolve_colour_from(parent: Optional[Node], code: str) -> str:
    """Walk up `parent` chain to resolve inherited colours 16 and 24."""
    while code in ("16", "24") and parent is not None and parent.code is not None:
        code = parent.code
        parent = parent.parent
    return code


def resolve_colour(node: Node) -> str:
    """Walk up the parent chain to resolve inherited colours 16 and 24."""
    code = node.code if node.code is not None else "16"
    return _resolve_colour_from(node.parent, code)


def colour_to_int(code: str) -> int:
    """Convert an LDraw colour string (decimal or 0x2RRGGBB) to an int."""
    return int(code, 16) if code.lower().startswith("0x") else int(code)


def _walk_tree(
    root: Node,
    root_m: np.ndarray,
    warnings: Optional[list[str]] = None,
) -> tuple[
    list[str],
    list[str],
    list[int],
    list[tuple[int, int, int, int, int, np.ndarray, bool]],
    list[tuple[str, int, int, np.ndarray, bool]],
]:
    """Walk the tree to collect parts, subs, places, sorted instances, and loose primitives."""
    parts: list[str] = []
    part_idx: dict[str, int] = {}
    subs: list[str] = ["main"]
    sub_idx: dict[str, int] = {"main": 0}
    places: list[int] = [0]
    raw_insts: list[tuple[int, int, int, int, int, np.ndarray, bool, int]] = []
    raw_loose: list[tuple[str, int, int, np.ndarray, bool, int]] = []
    root_l = gt_local(root_m)
    nodes = 1
    if nodes > MAX_NODES:
        raise ValueError(f"Model exceeds MAX_NODES cap ({MAX_NODES})")

    def walk(
        node: Node,
        chain: list[str],
        sub_i: int,
        place_i: int,
        mw: list[float],
        depth: int = 0,
        inverted: bool = False,
    ) -> None:
        nonlocal nodes
        if depth > MAX_DEPTH:
            raise _depth_error(chain)
        node_world: Optional[np.ndarray] = None
        for k, sub_ref in enumerate(node.loose):
            nodes += 1
            if nodes > MAX_NODES:
                raise ValueError(f"Model exceeds MAX_NODES cap ({MAX_NODES})")
            if node_world is None:
                node_world = rowmajor(mw)
            mat = node_world @ sub_ref.M
            col = colour_to_int(_resolve_colour_from(node, sub_ref.code))
            mirrored = bool((m4_det3(mat) < 0) != (inverted != sub_ref.inverted))
            raw_loose.append((sub_ref.name, col, node.loose_steps[k], mat, mirrored, len(raw_loose)))
        for child in node.children:
            nodes += 1
            if nodes > MAX_NODES:
                raise ValueError(f"Model exceeds MAX_NODES cap ({MAX_NODES})")
            mc = gl_mul(mw, child.L)
            if child.is_model:
                if child.name in chain[1:]:
                    idx = chain.index(child.name, 1)
                    cycle = " > ".join(chain[idx:] + [child.name])
                    raise ValueError(f"sub-model cycle: {cycle}")
                child_chain = chain + [child.name]
                sub_path = " > ".join(child_chain)
                if sub_path not in sub_idx:
                    sub_idx[sub_path] = len(subs)
                    subs.append(sub_path)
                c_sub = sub_idx[sub_path]
                c_place = len(places)
                places.append(c_sub)
                walk(child, child_chain, c_sub, c_place, mc, depth + 1, inverted != child.inverted)
            elif child.type:
                mat = rowmajor(mc)
                if _sheared(mat):
                    if warnings is not None:
                        warnings.append(f"{child.name}: sheared matrix on type-1 line, skipping")
                    continue
                part_name = normalize_sub_name(child.name)
                if part_name not in part_idx:
                    part_idx[part_name] = len(parts)
                    parts.append(part_name)
                p_i = part_idx[part_name]
                col = colour_to_int(resolve_colour(child))
                mirrored = bool((m4_det3(mat) < 0) != (inverted != child.inverted))
                walk_ord = len(raw_insts)
                raw_insts.append((p_i, col, child.step, sub_i, place_i, mat, mirrored, walk_ord))

    walk(root, ["main"], 0, 0, root_l)
    raw_insts.sort(key=lambda row: (row[2], row[7]))
    raw_loose.sort(key=lambda row: (row[2], row[5]))
    inst = [row[:7] for row in raw_insts]
    loose = [row[:5] for row in raw_loose]
    return parts, subs, places, inst, loose


def list_instances(
    root: Node,
    root_m: np.ndarray,
) -> tuple[list[str], list[str], list[int], list[tuple[int, int, int, int, int, np.ndarray, bool]]]:
    """Walk the tree to collect parts, subs, places, and sorted instances."""
    parts, subs, places, inst, _loose = _walk_tree(root, root_m, None)
    return parts, subs, places, inst


@dataclass
class Model:
    """Loaded LDraw model instance table.

    Each `inst` entry is `(part, colour, step, sub, place, matrix, mirrored)`, where
    `matrix` is a `(4, 4)` `numpy.float64` world transform array.
    """

    parts: list[str]
    subs: list[str]
    places: list[int]
    inst: list[tuple[int, int, int, int, int, np.ndarray, bool]]
    max_step: int
    warnings: list[str]
    loader: Optional[Loader] = field(default=None, repr=False, compare=False)
    loose: list[tuple[str, int, int, np.ndarray, bool]] = field(default_factory=list)


def load(model_path: str | Path, library_dir: str | Path, *, data: Optional[bytes] = None) -> Model:
    """Load an LDraw .ldr or .mpd model into its instance table.

    If `data` is given, it is decoded instead of reading `model_path` from disk.
    `matrix` in each `Model.inst` entry is a `(4, 4)` `numpy.float64` array.
    """
    model_file = Path(model_path)
    _validate_file_name(model_file.name)
    text = clean_text(data.decode("utf-8-sig", errors="replace")) if data is not None else read_ldraw_text(model_file)
    loader = Loader(library_dir)
    main = loader.set_model_text(text, model_file.name)
    root = build_tree(loader, main)
    compute_steps(root)
    parts, subs, places, inst, loose = _walk_tree(root, root_matrix(), loader.warnings)
    max_step = max(
        max((row[2] for row in inst), default=0),
        max((row[2] for row in loose), default=0),
    )
    return Model(
        parts=parts,
        subs=subs,
        places=places,
        inst=inst,
        max_step=max_step,
        warnings=list(loader.warnings),
        loader=loader,
        loose=loose,
    )
