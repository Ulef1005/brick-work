"""#1702 findings 7 to 9: dropped geometry, out-of-range coordinates and invalid direct colours."""

from __future__ import annotations

from pathlib import Path
import sys

import numpy as np
import pytest

from brickwork.ldraw3d import convert
from brickwork.ldraw3d import write as write_mod
from brickwork.ldraw3d.colour import Library
from brickwork.ldraw3d.load import load
from brickwork.ldraw3d.parts import parts_list

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ldraw3d_glbread import Glb  # noqa: E402

LDRAW = Path(__file__).resolve().parent / "fixtures" / "model3d" / "ldraw"
BOX = "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat"
TRIANGLE = "3 16 0 0 0 10 0 0 0 0 10"
NOT_DRAWN = "faces or lines written directly in a model are not drawn"


def _write(path: Path, *lines: str) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_headerless_embedded_part_is_drawn_and_counted(tmp_path: Path) -> None:
    mpd = _write(
        tmp_path / "custom.mpd",
        "0 FILE main.ldr",
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 custom.dat",
        "0 FILE custom.dat",
        TRIANGLE,
    )
    lines, warnings = parts_list(mpd, LDRAW)
    assert lines == [{"part": "custom.dat", "colour": 4, "quantity": 1}]
    assert warnings == []
    stats = convert(mpd, LDRAW, tmp_path, "custom")
    assert stats.instances == 1
    assert stats.triangles > 0


def test_embedded_block_with_explicit_model_type_stays_a_model(tmp_path: Path) -> None:
    mpd = _write(
        tmp_path / "explicit.mpd",
        "0 FILE main.ldr",
        BOX,
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 sub.ldr",
        "0 FILE sub.ldr",
        "0 !LDRAW_ORG Model",
        TRIANGLE,
    )
    model = load(mpd, LDRAW)
    assert model.parts == ["bwt-box.dat"]
    assert model.warnings == [f"sub.ldr: {NOT_DRAWN}"]


def test_face_in_the_main_model_warns(tmp_path: Path) -> None:
    ldr = _write(tmp_path / "loose_face.ldr", BOX, TRIANGLE)
    assert load(ldr, LDRAW).warnings == [f"loose_face.ldr: {NOT_DRAWN}"]


def test_submodel_with_a_line_warns_once_when_instanced_twice(tmp_path: Path) -> None:
    mpd = _write(
        tmp_path / "twice.mpd",
        "0 FILE main.ldr",
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 sub.ldr",
        "1 4 60 0 0 1 0 0 0 1 0 0 0 1 sub.ldr",
        "0 FILE sub.ldr",
        BOX,
        "2 24 0 0 0 10 0 0",
    )
    assert load(mpd, LDRAW).warnings == [f"sub.ldr: {NOT_DRAWN}"]


def test_out_of_range_numbers_are_skipped_and_the_output_is_finite(tmp_path: Path) -> None:
    mpd = _write(
        tmp_path / "huge.mpd",
        "0 FILE main.ldr",
        "1 4 0 0 0 1 0 0 0 1 0 0 0 1 custom.dat",
        "1 4 1e39 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
        "0 FILE custom.dat",
        TRIANGLE,
        "3 16 1e39 0 0 10 0 0 0 0 10",
        "2 24 0 0 0 1e39 0 0",
        "4 16 0 0 0 10 0 0 10 0 10 0 0 -1e39",
    )
    stats = convert(mpd, LDRAW, tmp_path, "huge")
    assert stats.instances == 1
    for line_type in ("1", "2", "3", "4"):
        assert sum(f"type-{line_type} line (number out of range)" in w for w in stats.warnings) == 1
    glb = Glb((tmp_path / "huge.glb").read_bytes())
    for i, node in enumerate(glb.j["nodes"]):
        for prim in glb.j["meshes"][node["mesh"]]["primitives"]:
            assert np.isfinite(glb.acc(prim["attributes"]["POSITION"])).all()
        if "extensions" in node:
            assert all(np.isfinite(a).all() for a in glb.instances(i))


def test_composed_overflow_is_refused(tmp_path: Path) -> None:
    ldr = _write(tmp_path / "box.ldr", BOX)
    model = load(ldr, LDRAW)
    model.inst[0][5][0, 3] = 1e39
    with np.errstate(over="ignore", invalid="ignore"):
        with pytest.raises(ValueError, match="model has coordinates out of range"):
            write_mod.build(model, LDRAW, credit={}, source_sha256="")


@pytest.mark.parametrize("code", ["0x20000000", "0x2FF00", "0x2GG0000"])
def test_library_rejects_a_malformed_direct_colour(code: str) -> None:
    lib = Library()
    lib.load_config(LDRAW / "LDConfig.ldr")
    assert lib.get(code) is None
    assert lib.warnings == []


def test_invalid_direct_colour_is_reported_in_the_stats(tmp_path: Path) -> None:
    ldr = _write(tmp_path / "bad_colour.ldr", "1 0x20000000 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat")
    stats = convert(ldr, LDRAW, tmp_path, "bad_colour")
    assert f"Unknown colour {0x20000000}, drawn as colour 16" in stats.warnings


def test_valid_direct_colour_still_works(tmp_path: Path) -> None:
    ldr = _write(tmp_path / "direct.ldr", "1 0x2FF0000 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat")
    stats = convert(ldr, LDRAW, tmp_path, "direct")
    assert stats.warnings == []
