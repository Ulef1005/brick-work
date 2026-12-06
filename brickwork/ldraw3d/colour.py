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


def _parse_luminance(tok: str) -> Optional[float]:
    """Parse an inline numeric or LUMINANCE<n> token into [0, 1]."""
    tail = tok[9:] if tok.startswith("LUMINANCE") else tok
    match = re.match(r"^[+-]?\d+", tail)
    if match is None:
        return None
    return max(0.0, min(1.0, int(match.group(0)) / 255.0))


class Library:
    """LDraw colour library parsed from LDConfig.ldr."""

    FINISH = FINISHES

    def __init__(self) -> None:
        self.mats: dict[str, Mat] = {}

    def parse_directive(self, directive: str) -> Mat:
        """Parse one `0 !COLOUR ...` directive suffix into a Mat."""
        toks = _tokenize_directive(directive)
        name = toks[0]
        code: Optional[str] = None
        fill = "#FF00FF"
        edge = "#FF00FF"
        alpha = 1.0
        lum = 0.0
        finish: Optional[str] = None
        edge_mat: Optional[Mat] = None
        k = 1
        while k < len(toks):
            tok = toks[k]
            k += 1
            inline_lum = _parse_luminance(tok)
            if inline_lum is not None:
                lum = inline_lum
                continue
            u = tok.upper()
            if u == "CODE":
                code = toks[k]
                k += 1
            elif u == "VALUE":
                fill = toks[k]
                k += 1
                if fill.lower().startswith("0x"):
                    fill = "#" + fill[2:]
            elif u == "EDGE":
                e = toks[k]
                k += 1
                if e.lower().startswith("0x"):
                    edge = "#" + e[2:]
                elif e.startswith("#"):
                    edge = e
                else:
                    ref = self.mats.get(e)
                    if ref is None:
                        raise ValueError(f"bad edge colour {e}")
                    edge_mat = ref.edge
            elif u == "ALPHA":
                alpha = max(0.0, min(1.0, int(toks[k]) / 255.0))
                k += 1
            elif u == "LUMINANCE":
                lum = max(0.0, min(1.0, int(toks[k]) / 255.0))
                k += 1
            elif u in self.FINISH:
                finish = u
            elif u == "MATERIAL":
                k = len(toks)
            else:
                raise ValueError(f"unknown token {tok}")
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
        return Mat(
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

    def add(self, mat: Mat) -> None:
        """Add a colour if its code is not already registered."""
        if mat.code is not None and mat.code not in self.mats:
            self.mats[mat.code] = mat

    def add_defaults(self) -> None:
        """Register default colours 16 (main) and 24 (edge) when absent."""
        self.add(self.parse_directive(" Main_Colour CODE 16 VALUE #FF8080 EDGE #333333"))
        self.add(self.parse_directive(" Edge_Colour CODE 24 VALUE #A0A0A0 EDGE #333333"))

    def load_config(self, path: str | Path) -> None:
        """Load colour directives from LDConfig.ldr and register default colours."""
        text = Path(path).read_text(encoding="utf-8", errors="replace")
        for line in text.split("\n"):
            if line.startswith("0 !COLOUR"):
                self.add(self.parse_directive(line[len("0 !COLOUR") :]))
        self.add_defaults()

    def get(self, code: str | int) -> Optional[Mat]:
        """Look up a colour by code, resolving 0x2RRGGBB direct colours on demand."""
        key = str(code)
        mat = self.mats.get(key)
        if mat is None and key.lower().startswith("0x2"):
            c = key[3:]
            mat = self.parse_directive(f" Direct_Color_{c} CODE -1 VALUE #{c} EDGE #{c}")
            self.mats[key] = mat
        return mat
