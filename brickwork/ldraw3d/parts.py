"""Build a sorted parts list from an LDraw model, returning (lines, warnings) where a figure counts its pieces."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from .load import load


def lines_of(model) -> list[dict]:
    """Return the sorted (part, colour, quantity) lines of a loaded model."""
    counts = Counter((model.parts[row[0]], row[1]) for row in model.inst)
    return [
        {"part": part, "colour": colour, "quantity": quantity}
        for (part, colour), quantity in sorted(counts.items())
    ]


def parts_list(model_path: str | Path, library_dir: str | Path) -> tuple[list[dict], list[str]]:
    """Return sorted (part, colour, quantity) lines and loader warnings for an LDraw model."""
    model = load(model_path, library_dir)
    return lines_of(model), list(model.warnings)
