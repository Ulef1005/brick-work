"""Tests for brickwork.ldraw3d.colour and brickwork.ldraw3d.load."""

import ast
from collections import Counter
from pathlib import Path
import shutil

import pytest

from brickwork.ldraw3d.colour import Library, hex_linear
from brickwork.ldraw3d.load import load

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "model3d"
FIXTURE_MPD = FIXTURE_DIR / "fixture.mpd"
FIXTURE_LDRAW = FIXTURE_DIR / "ldraw"


def test_fixture_instance_counts() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    assert len(model.inst) == 8
    counts = Counter(model.parts[row[0]] for row in model.inst)
    assert counts == {"bwt-box.dat": 5, "bwt-wedge.dat": 2, "bwt-combo.dat": 1}


def test_tower_and_main_instances() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    tower_sub = model.subs.index("main > tower.ldr")
    tower_insts = [row for row in model.inst if row[3] == tower_sub]
    main_insts = [row for row in model.inst if row[3] == 0]
    assert len(tower_insts) == 2
    assert all(model.parts[row[0]] == "bwt-box.dat" for row in tower_insts)
    assert all(row[1] == 2 for row in tower_insts)
    assert all(row[4] == 1 for row in tower_insts)
    assert len(main_insts) == 6
    assert all(row[4] == 0 for row in main_insts)


def test_mirrored_instance() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    mirrored = [row for row in model.inst if row[6]]
    assert len(mirrored) == 1
    assert model.parts[mirrored[0][0]] == "bwt-wedge.dat"


def test_steps_and_max_step() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    assert [row[2] for row in model.inst] == [0, 0, 0, 1, 2, 2, 3, 3]
    assert model.max_step == 3
    red_box_steps = [row[2] for row in model.inst if model.parts[row[0]] == "bwt-box.dat" and row[1] == 4]
    assert red_box_steps == [0, 0, 3]


def test_primitive_not_an_instance() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    assert "bwt-quad.dat" not in model.parts


def test_missing_part_drops_instances_and_warns(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "fixture.mpd"
    ldraw_copy = tmp_path / "ldraw"
    shutil.copy2(FIXTURE_MPD, mpd_copy)
    shutil.copytree(FIXTURE_LDRAW, ldraw_copy)
    (ldraw_copy / "parts" / "bwt-wedge.dat").unlink()
    model = load(mpd_copy, ldraw_copy)
    assert len(model.inst) == 6
    assert len(model.warnings) == 1
    assert "bwt-wedge.dat" in model.warnings[0]


def test_ldraw3d_has_no_brickwork_imports() -> None:
    pkg_dir = Path(__file__).resolve().parent.parent / "brickwork" / "ldraw3d"
    py_files = list(pkg_dir.rglob("*.py"))
    assert py_files
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name != "brickwork" and not alias.name.startswith("brickwork.")
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module != "brickwork" and not node.module.startswith("brickwork.")


def test_subs_includes_parent_without_direct_parts(tmp_path: Path) -> None:
    assert load(FIXTURE_MPD, FIXTURE_LDRAW).subs == ["main", "main > tower.ldr"]
    mpd_copy = tmp_path / "nested.mpd"
    mpd_copy.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 2 60 0 0 1 0 0 0 1 0 0 0 1 tower.ldr",
                "0 FILE tower.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 roof.ldr",
                "0 FILE roof.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd_copy, FIXTURE_LDRAW)
    assert model.subs == ["main", "main > tower.ldr", "main > tower.ldr > roof.ldr"]


def test_submodel_placed_twice_shares_sub_and_splits_places(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "twice.mpd"
    text = FIXTURE_MPD.read_text(encoding="utf-8").replace(
        "1 2 60 0 0 1 0 0 0 1 0 0 0 1 tower.ldr",
        "1 2 60 0 0 1 0 0 0 1 0 0 0 1 tower.ldr\n1 2 120 0 0 1 0 0 0 1 0 0 0 1 tower.ldr",
    )
    mpd_copy.write_text(text, encoding="utf-8")
    model = load(mpd_copy, FIXTURE_LDRAW)
    assert model.subs == ["main", "main > tower.ldr"]
    tower_sub = model.subs.index("main > tower.ldr")
    assert model.places.count(tower_sub) == 2
    tower_places = {row[4] for row in model.inst if row[3] == tower_sub}
    assert len(tower_places) == 2


def test_colours(tmp_path: Path) -> None:
    lib = Library()
    lib.load_config(FIXTURE_LDRAW / "LDConfig.ldr")
    c43 = lib.get("43")
    assert c43 is not None
    assert c43.transparent is True
    assert c43.alpha == pytest.approx(128.0 / 255.0)
    c383 = lib.get("383")
    assert c383 is not None
    assert c383.metal == 1.0
    assert c383.rough == 0.0
    direct = lib.get("0x21040C0")
    assert direct is not None
    assert direct.rgb == pytest.approx(hex_linear("#1040C0"))
    empty_cfg = tmp_path / "LDConfig.ldr"
    empty_cfg.write_text("", encoding="utf-8")
    default_lib = Library()
    default_lib.load_config(empty_cfg)
    c16 = default_lib.get("16")
    c24 = default_lib.get("24")
    assert c16 is not None and c16.rgb == pytest.approx(hex_linear("#FF8080"))
    assert c24 is not None and c24.rgb == pytest.approx(hex_linear("#A0A0A0"))


def test_places_preorder_for_nested_submodel_placed_twice(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "nested_twice.mpd"
    mpd_copy.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 2 60 0 0 1 0 0 0 1 0 0 0 1 tower.ldr",
                "1 2 120 0 0 1 0 0 0 1 0 0 0 1 tower.ldr",
                "0 FILE tower.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 16 0 -30 0 1 0 0 0 1 0 0 0 1 roof.ldr",
                "0 FILE roof.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd_copy, FIXTURE_LDRAW)
    assert model.places == [0, 1, 2, 1, 2]


def test_every_instance_sub_equals_places_place() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    assert all(row[3] == model.places[row[4]] for row in model.inst)


def test_file_name_with_separator_is_a_load_error(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "bad.mpd"
    mpd_copy.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bad > part.dat",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=" > "):
        load(mpd_copy, FIXTURE_LDRAW)
