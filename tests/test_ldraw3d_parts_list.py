"""Tests for the LDraw parts list helper."""

from __future__ import annotations

from pathlib import Path

from brickwork.ldraw3d.parts import parts_list

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "model3d"
MODEL = FIXTURE_DIR / "fixture.mpd"
LDRAW = FIXTURE_DIR / "ldraw"


def test_fixture_parts_list() -> None:
    lines, warnings = parts_list(MODEL, LDRAW)
    assert lines == [
        {"part": "bwt-box.dat", "colour": 2, "quantity": 2},
        {"part": "bwt-box.dat", "colour": 4, "quantity": 3},
        {"part": "bwt-combo.dat", "colour": 1, "quantity": 1},
        {"part": "bwt-wedge.dat", "colour": 1, "quantity": 2},
    ]
    assert warnings == []


def test_missing_part_warns_and_keeps_other_parts(tmp_path: Path) -> None:
    ldr = tmp_path / "missing.ldr"
    ldr.write_text(
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n"
        "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-missing.dat\n",
        encoding="utf-8",
    )
    lines, warnings = parts_list(ldr, LDRAW)
    assert lines == [{"part": "bwt-box.dat", "colour": 4, "quantity": 1}]
    assert any("bwt-missing.dat" in warning for warning in warnings)
