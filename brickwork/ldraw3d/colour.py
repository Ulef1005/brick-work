"""LDraw LDConfig colour table and direct colour parsing."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Optional

FINISHES: dict[str, tuple[float, float]] = {
    "CHROME": (0.0, 1.0),
    "PEARLESCENT": (0.3, 0.25),
    "RUBBER": (0.9, 0.0),
    "MATTE_METALLIC": (0.8, 0.4),
    "METAL": (0.2, 0.85),
}


def clean_text(text: str) -> str:
    """Normalize line endings and strip leading BOM and trailing DOS EOF."""
    if text.startswith("\ufeff"):
        text = text[1:]
    stripped = text.rstrip("\r\n")
    if stripped.endswith("\x1a"):
        text = stripped.rstrip("\x1a\r\n")
    # LDraw ends lines only at CRLF, LF or CR; str.splitlines would also split on
    # form feeds and Unicode separators inside comments.
    return "\n".join(re.split(r"\r\n|\r|\n", text))


def read_ldraw_text(path: str | Path) -> str:
    """Read a UTF-8 LDraw text file, tolerating a BOM and trailing DOS EOF."""
    return clean_text(Path(path).read_text(encoding="utf-8-sig", errors="replace"))


def _parse_hex_colour(tok: str, *, allow_bare: bool = False) -> Optional[str]:
    """Normalize #RRGGBB, 0xRRGGBB, or optional bare RRGGBB to #RRGGBB."""
    if tok.lower().startswith("0x"):
        h = tok[2:]
    elif tok.startswith("#"):
        h = tok[1:]
    elif allow_bare:
        h = tok
    else:
        return None
    if len(h) != 6 or any(c not in "0123456789abcdefABCDEF" for c in h):
        return None
    return "#" + h


def srgb_to_linear(c: float) -> float:
    """Convert a single sRGB channel in [0, 1] to linear light."""
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def hex_linear(hex_str: str) -> list[float]:
    """Convert a #RRGGBB hex string to a 3-element linear RGB list."""
    h = hex_str.lstrip("#")
    return [srgb_to_linear(int(h[i : i + 2], 16) / 255.0) for i in (0, 2, 4)]


@dataclass
class Mat:
    """LDraw colour definition with PBR properties and paired edge material."""

    code: Optional[str]
    name: str
    rgb: list[float]
    alpha: float
    transparent: bool
    rough: float
    metal: float
    emissive: Optional[list[float]]
    edge: Optional[Mat] = None


class EdgeMat(Mat):
    """Edge line material associated with an LDraw colour."""


def _tokenize_directive(directive: str) -> list[str]:
    """Split an LDConfig !COLOUR directive, preserving leading space on the name token."""
    toks: list[str] = []
    i, n = 0, len(directive)
    first = True
    while i < n:
        j = i + 1 if first else i
        while j < n and directive[j] not in " \t":
            j += 1
        toks.append(directive[i:j])
        first = False
        i = j
        while i < n and directive[i] in " \t":
            i += 1
    return toks


def _parse_byte_fraction(tok: str) -> float:
    """Parse an integer 0..255 token into a clamped [0, 1] float."""
    return max(0.0, min(1.0, int(tok) / 255.0))


def _inline_luminance_token(tok: str) -> Optional[str]:
    """Return the numeric tail if tok is an inline numeric or LUMINANCE<n> token."""
    tail = tok[9:] if tok.upper().startswith("LUMINANCE") else tok
    return tail if re.fullmatch(r"[+-]?\d+", tail) else None


class Library:
    """LDraw colour library parsed from LDConfig.ldr."""

    FINISH = FINISHES

    def __init__(self) -> None:
        self.mats: dict[str, Mat] = {}
        self.warnings: list[str] = []

    def _parse_directive(
        self,
        directive: str,
        line_no: Optional[int] = None,
    ) -> tuple[Mat, Optional[str]]:
        """Parse one `0 !COLOUR ...` directive suffix into `(Mat, pending_edge_code)`."""
        toks = _tokenize_directive(directive)
        name = toks[0] if toks else ""
        code: Optional[str] = None
        fill = "#FF00FF"
        edge = "#FF00FF"
        alpha = 1.0
        lum = 0.0
        finish: Optional[str] = None
        edge_mat: Optional[Mat] = None
        pending_edge: Optional[str] = None
        loc = f"LDConfig line {line_no}" if line_no is not None else "LDConfig"
        k = 1
        while k < len(toks):
            tok = toks[k]
            k += 1
            lum_tail = _inline_luminance_token(tok)
            if lum_tail is not None:
                try:
                    lum = _parse_byte_fraction(lum_tail)
                except (ValueError, OverflowError):
                    self.warnings.append(f"{loc}: invalid LUMINANCE value {tok!r}")
                continue
            u = tok.upper()
            if u == "CODE":
                if k >= len(toks):
                    self.warnings.append(f"{loc}: missing CODE value")
                else:
                    try:
                        code = str(int(toks[k]))
                    except (ValueError, OverflowError):
                        self.warnings.append(f"{loc}: invalid CODE value {toks[k]!r}")
                    k += 1
            elif u == "VALUE":
                if k >= len(toks):
                    self.warnings.append(f"{loc}: missing VALUE colour")
                else:
                    parsed_fill = _parse_hex_colour(toks[k], allow_bare=True)
                    if parsed_fill is None:
                        self.warnings.append(f"{loc}: invalid VALUE colour {toks[k]!r}")
                    else:
                        fill = parsed_fill
                    k += 1
            elif u == "EDGE":
                if k >= len(toks):
                    self.warnings.append(f"{loc}: missing EDGE value")
                else:
                    e = toks[k]
                    k += 1
                    edge_mat = None
                    pending_edge = None
                    parsed_edge = _parse_hex_colour(e)
                    if parsed_edge is not None:
                        edge = parsed_edge
                    elif e.lower().startswith("0x") or e.startswith("#"):
                        self.warnings.append(f"{loc}: invalid EDGE colour {e!r}")
                    else:
                        try:
                            pending_edge = str(int(e))
                        except (ValueError, OverflowError):
                            self.warnings.append(f"{loc}: invalid EDGE colour {e!r}")
            elif u == "ALPHA":
                if k >= len(toks):
                    self.warnings.append(f"{loc}: missing ALPHA value")
                else:
                    try:
                        alpha = _parse_byte_fraction(toks[k])
                    except (ValueError, OverflowError):
                        self.warnings.append(f"{loc}: invalid ALPHA value {toks[k]!r}")
                    k += 1
            elif u == "LUMINANCE":
                if k >= len(toks):
                    self.warnings.append(f"{loc}: missing LUMINANCE value")
                else:
                    try:
                        lum = _parse_byte_fraction(toks[k])
                    except (ValueError, OverflowError):
                        self.warnings.append(f"{loc}: invalid LUMINANCE value {toks[k]!r}")
                    k += 1
            elif u in self.FINISH:
                finish = u
            elif u == "MATERIAL":
                k = len(toks)
            else:
                self.warnings.append(f"{loc}: unknown token {tok!r}")
        rgb = hex_linear(fill)
        rough, metal = self.FINISH.get(finish, (0.3, 0.0)) if finish else (0.3, 0.0)
        emissive = [c * lum for c in rgb] if lum != 0.0 else None
        transparent = alpha < 1.0
        if edge_mat is None:
            edge_mat = EdgeMat(
                code=code,
                name=f"{name} - Edge",
                rgb=hex_linear(edge),
                alpha=alpha,
                transparent=transparent,
                rough=1.0,
                metal=0.0,
                emissive=None,
                edge=None,
            )
        mat = Mat(
            code=code,
            name=name,
            rgb=rgb,
            alpha=alpha,
            transparent=transparent,
            rough=rough,
            metal=metal,
            emissive=emissive,
            edge=edge_mat,
        )
        return mat, pending_edge

    def parse_directive(self, directive: str) -> Mat:
        """Parse one `0 !COLOUR ...` directive suffix into a Mat."""
        mat, pending_edge = self._parse_directive(directive)
        if pending_edge is not None:
            ref = self.mats.get(pending_edge)
            if ref is not None and ref.edge is not None:
                mat.edge = ref.edge
            else:
                self.warnings.append(
                    f"LDConfig: unknown edge colour {pending_edge!r}, using default edge colour"
                )
        return mat

    def add(self, mat: Mat) -> None:
        """Add a colour if its code is not already registered."""
        if mat.code is not None and mat.code not in self.mats:
            self.mats[mat.code] = mat

    def add_defaults(self) -> None:
        """Register default colours 16 (main) and 24 (edge) when absent."""
        self.add(self.parse_directive(" Main_Colour CODE 16 VALUE #FF8080 EDGE #333333"))
        self.add(self.parse_directive(" Edge_Colour CODE 24 VALUE #A0A0A0 EDGE #333333"))

    def _resolve_pending_edges(self, pending: list[tuple[Mat, str, int]]) -> None:
        """Resolve deferred EDGE code references after the full config is loaded."""
        pending_map: dict[int, tuple[Mat, str, int]] = {id(m): (m, ec, ln) for m, ec, ln in pending}
        for start_mat, _, _ in pending:
            if id(start_mat) not in pending_map:
                continue
            chain: list[Mat] = []
            visiting: set[int] = set()
            cur: Mat = start_mat
            resolved: Optional[Mat] = None
            while True:
                entry = pending_map.get(id(cur))
                if entry is None:
                    resolved = cur.edge
                    break
                _, edge_code, ln = entry
                ref = self.mats.get(edge_code)
                if ref is None:
                    self.warnings.append(
                        f"LDConfig line {ln}: unknown edge colour {edge_code!r}, using default edge colour"
                    )
                    resolved = cur.edge
                    break
                if ref is cur or id(ref) in visiting:
                    self.warnings.append(
                        f"LDConfig line {ln}: cyclic edge colour {edge_code!r}, using default edge colour"
                    )
                    resolved = cur.edge
                    break
                visiting.add(id(cur))
                chain.append(cur)
                cur = ref
            for m in chain:
                if resolved is not None:
                    m.edge = resolved
                pending_map.pop(id(m), None)
            pending_map.pop(id(cur), None)

    def load_config(self, path: str | Path) -> None:
        """Load colour directives from LDConfig.ldr and register default colours."""
        cfg_path = Path(path)
        try:
            text = read_ldraw_text(cfg_path)
        except OSError as exc:
            self.warnings.append(f"Missing LDConfig file {cfg_path}: {exc}")
            self.add_defaults()
            return
        pending: list[tuple[Mat, str, int]] = []
        for line_no, line in enumerate(text.split("\n"), start=1):
            stripped = line.lstrip(" \t")
            m = re.match(r"^0[ \t]+!COLOUR(?:[ \t]+(.*))?$", stripped)
            if m is None:
                continue
            rest = (m.group(1) or "").strip(" \t")
            if not rest:
                continue
            mat, pending_edge = self._parse_directive(" " + rest, line_no=line_no)
            self.add(mat)
            if pending_edge is not None:
                pending.append((mat, pending_edge, line_no))
        self.add_defaults()
        self._resolve_pending_edges(pending)

    def get(self, code: str | int) -> Optional[Mat]:
        """Look up a colour by code, resolving 0x2RRGGBB direct colours on demand."""
        key = str(code)
        mat = self.mats.get(key)
        if mat is None and re.fullmatch(r"0[xX]2[0-9a-fA-F]{6}", key):
            c = key[3:]
            mat = self.parse_directive(f" Direct_Color_{c} CODE -1 VALUE #{c} EDGE #{c}")
            self.mats[key] = mat
        return mat
