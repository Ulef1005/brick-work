"""Tests for brickwork.ldraw3d.colour and brickwork.ldraw3d.load."""

import ast
from collections import Counter
from pathlib import Path
import shutil
import time

import numpy as np
import pytest

import brickwork.ldraw3d.load as load_mod
from brickwork.ldraw3d.colour import Library, clean_text, hex_linear
from brickwork.ldraw3d.load import Loader, Node, list_instances, load, root_matrix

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


def test_colour_24_inherits_from_referencing_line(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "fixture_24.mpd"
    text = FIXTURE_MPD.read_text(encoding="utf-8").replace(
        "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
        "1 24 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
        1,
    )
    mpd_copy.write_text(text, encoding="utf-8")
    model = load(mpd_copy, FIXTURE_LDRAW)
    tower_sub = model.subs.index("main > tower.ldr")
    tower_insts = [row for row in model.inst if row[3] == tower_sub]
    assert len(tower_insts) == 2
    assert all(row[1] == 2 for row in tower_insts)


def test_bom_and_dos_eof_tolerated(tmp_path: Path) -> None:
    mpd_bom = tmp_path / "bom.mpd"
    mpd_bom.write_text(
        "\ufeff" + FIXTURE_MPD.read_text(encoding="utf-8") + "\x1a",
        encoding="utf-8",
    )
    model = load(mpd_bom, FIXTURE_LDRAW)
    assert len(model.inst) == 8
    assert model.warnings == []

    cfg_bom = tmp_path / "LDConfig.ldr"
    cfg_bom.write_text(
        "\ufeff" + (FIXTURE_LDRAW / "LDConfig.ldr").read_text(encoding="utf-8") + "\x1a",
        encoding="utf-8",
    )
    lib = Library()
    lib.load_config(cfg_bom)
    c1 = lib.get("1")
    assert c1 is not None
    assert c1.rgb == pytest.approx(hex_linear("#1040C0"))
    assert lib.warnings == []


def test_malformed_lines_and_zero_determinant_warn_and_skip(tmp_path: Path) -> None:
    bad_mpd = tmp_path / "malformed.mpd"
    bad_mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 4 0 0 0",
                "1 4 0 bad 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1",
                "9 0 0 0 1",
                "1 4 0 0 0 0 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 2 60 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(bad_mpd, FIXTURE_LDRAW)
    assert len(model.inst) == 2
    assert len(model.warnings) == 5
    for line_no, w in zip((3, 4, 5, 6, 7), model.warnings):
        assert "malformed.mpd" in w
        assert str(line_no) in w


def test_ldconfig_errors_warn_and_recover(tmp_path: Path) -> None:
    ldraw_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, ldraw_copy)
    (ldraw_copy / "LDConfig.ldr").write_text(
        "\n".join(
            [
                "0 !COLOUR",
                "0 !COLOUR Unknown_Tok CODE 10 VALUE #112233 BOGUS EDGE #202020",
                "0 !COLOUR Forward_Edge CODE 11 VALUE #445566 EDGE 12",
                "0 !COLOUR Missing_Edge CODE 13 VALUE #778899 EDGE 99999",
                "0 !COLOUR Target_Edge CODE 12 VALUE #102030 EDGE #ABCDEF",
            ]
        ),
        encoding="utf-8",
    )
    lib = Library()
    lib.load_config(ldraw_copy / "LDConfig.ldr")
    c10 = lib.get("10")
    c11 = lib.get("11")
    c13 = lib.get("13")
    assert c10 is not None and c10.rgb == pytest.approx(hex_linear("#112233"))
    assert c11 is not None and c11.edge is not None
    assert c11.edge.rgb == pytest.approx(hex_linear("#ABCDEF"))
    assert c13 is not None and c13.edge is not None
    assert any("BOGUS" in w for w in lib.warnings)
    assert any("99999" in w for w in lib.warnings)

    model = load(FIXTURE_MPD, ldraw_copy)
    assert len(model.inst) == 8
    assert any("BOGUS" in w for w in model.warnings)
    assert any("99999" in w for w in model.warnings)


def test_missing_ldconfig_warns_and_uses_defaults(tmp_path: Path) -> None:
    ldraw_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, ldraw_copy)
    (ldraw_copy / "LDConfig.ldr").unlink()
    loader = Loader(ldraw_copy)
    assert loader.lib.get("16") is not None
    assert loader.lib.get("24") is not None
    assert any("LDConfig" in w for w in loader.warnings)

    model = load(FIXTURE_MPD, ldraw_copy)
    assert len(model.inst) == 8
    assert any("LDConfig" in w for w in model.warnings)


def test_submodel_cycles_and_max_nodes_cap(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    self_mpd = tmp_path / "self_cycle.mpd"
    self_mpd.write_text(
        "\n".join(
            [
                "0 FILE a.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"sub-model cycle: a\.ldr > a\.ldr"):
        load(self_mpd, FIXTURE_LDRAW)

    pair_mpd = tmp_path / "pair_cycle.mpd"
    pair_mpd.write_text(
        "\n".join(
            [
                "0 FILE a.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 b.ldr",
                "0 FILE b.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 a.ldr",
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=r"sub-model cycle: a\.ldr > b\.ldr > a\.ldr"):
        load(pair_mpd, FIXTURE_LDRAW)

    assert load_mod.MAX_NODES == 5_000_000
    monkeypatch.setattr(load_mod, "MAX_NODES", 4)
    with pytest.raises(ValueError, match="MAX_NODES"):
        load(FIXTURE_MPD, FIXTURE_LDRAW)


def test_case_insensitive_library_and_embedded_submodels(tmp_path: Path) -> None:
    ldraw_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, ldraw_copy)
    tmp_box = ldraw_copy / "parts" / "tmp-box.dat"
    (ldraw_copy / "parts" / "bwt-box.dat").rename(tmp_box)
    tmp_box.rename(ldraw_copy / "parts" / "BWT-Box.dat")

    model = load(FIXTURE_MPD, ldraw_copy)
    assert len(model.inst) == 8
    assert "bwt-box.dat" in model.parts
    assert model.warnings == []

    mpd_case = tmp_path / "case_subs.mpd"
    mpd_case.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 2 0 0 0 1 0 0 0 1 0 0 0 1 Tower.ldr",
                "1 2 60 0 0 1 0 0 0 1 0 0 0 1 tower.ldr",
                "0 FILE Tower.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    case_model = load(mpd_case, ldraw_copy)
    assert case_model.subs == ["main", "main > tower.ldr"]
    assert case_model.places == [0, 1, 1]
    assert len(case_model.inst) == 2


def test_indexed_library_file_deleted_after_indexing_warns(tmp_path: Path) -> None:
    ldraw_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, ldraw_copy)
    loader = Loader(ldraw_copy)
    assert "parts/bwt-wedge.dat" in loader.index
    (ldraw_copy / "parts" / "bwt-wedge.dat").unlink()

    assert loader.get("bwt-wedge.dat") is None
    assert len(loader.warnings) == 1
    assert "bwt-wedge.dat" in loader.warnings[0]


def test_submodel_depth_limit_raises_value_error(tmp_path: Path) -> None:
    assert load_mod.MAX_DEPTH == 64
    lines: list[str] = []
    for i in range(100):
        lines.append(f"0 FILE f{i}.ldr")
        target = f"f{i + 1}.ldr" if i < 99 else "bwt-box.dat"
        lines.append(f"1 4 0 0 0 1 0 0 0 1 0 0 0 1 {target}")
    deep_mpd = tmp_path / "deep.mpd"
    deep_mpd.write_text("\n".join(lines), encoding="utf-8")
    with pytest.raises(ValueError, match="sub-model nesting deeper than 64"):
        load(deep_mpd, FIXTURE_LDRAW)

    root = Node()
    cur = root
    for i in range(70):
        child = Node()
        child.name = f"f{i}.ldr"
        child.is_model = True
        child.parent = cur
        child.L = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]
        cur.children.append(child)
        cur = child
    with pytest.raises(ValueError, match="sub-model nesting deeper than 64"):
        list_instances(root, root_matrix())


def test_chained_forward_edge_and_cycle(tmp_path: Path) -> None:
    cfg = tmp_path / "LDConfig.ldr"
    cfg.write_text(
        "\n".join(
            [
                "0 !COLOUR C1 CODE 1 VALUE #111111 EDGE 3",
                "0 !COLOUR C2 CODE 2 VALUE #222222 EDGE 1",
                "0 !COLOUR C3 CODE 3 VALUE #333333 EDGE #ABCDEF",
            ]
        ),
        encoding="utf-8",
    )
    lib = Library()
    lib.load_config(cfg)
    c1 = lib.get("1")
    c2 = lib.get("2")
    assert c1 is not None and c1.edge is not None
    assert c2 is not None and c2.edge is not None
    assert c1.edge.rgb == pytest.approx(hex_linear("#ABCDEF"))
    assert c2.edge.rgb == pytest.approx(hex_linear("#ABCDEF"))
    assert lib.warnings == []

    cyc_cfg = tmp_path / "LDConfig_cycle.ldr"
    cyc_cfg.write_text(
        "\n".join(
            [
                "0 !COLOUR Cyc1 CODE 1 VALUE #111111 EDGE 2",
                "0 !COLOUR Cyc2 CODE 2 VALUE #222222 EDGE 1",
            ]
        ),
        encoding="utf-8",
    )
    cyc_lib = Library()
    cyc_lib.load_config(cyc_cfg)
    cyc1 = cyc_lib.get("1")
    assert cyc1 is not None and cyc1.edge is not None
    assert cyc1.edge.rgb == pytest.approx(hex_linear("#FF00FF"))
    assert any("cyclic" in w for w in cyc_lib.warnings)


def test_ldconfig_large_numbers_bare_value_and_unknown_token(tmp_path: Path) -> None:
    cfg = tmp_path / "LDConfig.ldr"
    cfg.write_text(
        "\n".join(
            [
                f"0 !COLOUR BigAlpha CODE 10 VALUE 112233 EDGE #202020 ALPHA {'1' + '0' * 4999}",
                f"0 !COLOUR BigLum CODE 11 VALUE #445566 EDGE #202020 LUMINANCE {'1' + '0' * 399}",
                "0 !COLOUR BadTok CODE 12 VALUE #778899 EDGE #202020 3DS",
            ]
        ),
        encoding="utf-8",
    )
    lib = Library()
    lib.load_config(cfg)
    c10 = lib.get("10")
    c11 = lib.get("11")
    c12 = lib.get("12")
    assert c10 is not None and c10.rgb == pytest.approx(hex_linear("#112233"))
    assert c11 is not None and c11.emissive is None
    assert c12 is not None and c12.emissive is None
    assert any("ALPHA" in w for w in lib.warnings)
    assert any("LUMINANCE" in w for w in lib.warnings)
    assert any("'3DS'" in w for w in lib.warnings)


def test_clean_text_cr_only_and_dos_eof_performance(tmp_path: Path) -> None:
    cr_mpd = tmp_path / "cr.mpd"
    cr_mpd.write_bytes(FIXTURE_MPD.read_text(encoding="utf-8").replace("\n", "\r").encode("utf-8"))
    model = load(cr_mpd, FIXTURE_LDRAW)
    assert len(model.inst) == 8
    assert model.warnings == []

    assert clean_text("a\rb\r\nc\n\x1a\x1a\r\n") == "a\nb\nc"

    payload = "\x1a" * 100_000 + "x"
    t0 = time.perf_counter()
    cleaned = clean_text(payload)
    elapsed = time.perf_counter() - t0
    assert cleaned == payload
    assert elapsed < 0.5


def test_embedded_mpd_warning_reports_mpd_line_number(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "fixture.mpd"
    text = FIXTURE_MPD.read_text(encoding="utf-8").replace(
        "1 16 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
        "1 16 0 -30 0",
        1,
    )
    mpd_copy.write_text(text, encoding="utf-8")
    model = load(mpd_copy, FIXTURE_LDRAW)
    assert len(model.warnings) == 1
    assert mpd_copy.name in model.warnings[0]
    assert ":15:" in model.warnings[0]


def test_only_cr_lf_and_crlf_end_a_line() -> None:
    text = "0 comment  1 16 0 0 0 1 0 0 0 1 0 0 0 1 x.dat\x0cmore\r\nb\rc\nd"
    assert clean_text(text).split("\n") == [
        "0 comment  1 16 0 0 0 1 0 0 0 1 0 0 0 1 x.dat\x0cmore",
        "b",
        "c",
        "d",
    ]


def test_overflowing_matrix_with_nan_determinant_is_skipped(tmp_path: Path) -> None:
    mpd_copy = tmp_path / "fixture_nan.mpd"
    text = FIXTURE_MPD.read_text(encoding="utf-8").replace(
        "1 16 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
        "1 16 0 -30 0 1 0 0 0 1e200 1e200 0 1e200 1e200 bwt-box.dat",
        1,
    )
    mpd_copy.write_text(text, encoding="utf-8")
    model = load(mpd_copy, FIXTURE_LDRAW)
    assert len(model.inst) == 7
    assert any("zero-determinant" in w for w in model.warnings)


def _two_part_step_numbers(path: Path, step_line: str) -> list[int]:
    path.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                step_line,
                "1 2 60 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    return [row[2] for row in load(path, FIXTURE_LDRAW).inst]


def test_rotstep_closes_step_like_step(tmp_path: Path) -> None:
    expected = _two_part_step_numbers(tmp_path / "step.ldr", "0 STEP")
    assert expected == [0, 1]
    assert _two_part_step_numbers(tmp_path / "rotstep.ldr", "0 ROTSTEP 0 0 180 REL") == expected


def test_rotstep_end_closes_step_like_step(tmp_path: Path) -> None:
    expected = _two_part_step_numbers(tmp_path / "step.ldr", "0 STEP")
    assert expected == [0, 1]
    assert _two_part_step_numbers(tmp_path / "rotstep_end.ldr", "0 ROTSTEP END") == expected


def test_invertnext_before_a_part_mirrors_that_instance_only(tmp_path: Path) -> None:
    ldr = tmp_path / "invertnext_part.ldr"
    ldr.write_text(
        "\n".join(
            [
                "0 BFC INVERTNEXT",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 4 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "0 BFC INVERTNEXT",
                "1 1 0 0 60 -1 0 0 0 1 0 0 0 1 bwt-wedge.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(ldr, FIXTURE_LDRAW)
    assert [row[6] for row in model.inst] == [True, False, False]


def test_invertnext_before_a_submodel_inverts_its_parts(tmp_path: Path) -> None:
    mpd = tmp_path / "invertnext_sub.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "0 BFC INVERTNEXT",
                "1 2 0 0 0 1 0 0 0 1 0 0 0 1 sub.ldr",
                "1 2 0 -30 0 1 0 0 0 1 0 0 0 1 sub.ldr",
                "0 FILE sub.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert [row[6] for row in model.inst] == [True, False]


def test_invertnext_double_inversion_cancels(tmp_path: Path) -> None:
    mpd = tmp_path / "invertnext_double.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "0 BFC INVERTNEXT",
                "1 2 0 0 0 1 0 0 0 1 0 0 0 1 sub.ldr",
                "0 FILE sub.ldr",
                "0 BFC INVERTNEXT",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert len(model.inst) == 1
    assert model.inst[0][6] is False


def test_invertnext_reaches_nested_submodels(tmp_path: Path) -> None:
    mpd = tmp_path / "invertnext_nested.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "0 BFC INVERTNEXT",
                "1 2 0 0 0 1 0 0 0 1 0 0 0 1 sub.ldr",
                "0 FILE sub.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 sub2.ldr",
                "0 FILE sub2.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert len(model.inst) == 1
    assert model.inst[0][6] is True


def test_invertnext_with_mirror_matrix_cancels(tmp_path: Path) -> None:
    mpd = tmp_path / "invertnext_mirror.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "0 BFC INVERTNEXT",
                "1 2 0 0 0 -1 0 0 0 1 0 0 0 1 sub.ldr",
                "0 FILE sub.ldr",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert len(model.inst) == 1
    assert model.inst[0][6] is False


def test_a_sheared_matrix_is_rejected_with_a_warning(tmp_path: Path) -> None:
    ldr = tmp_path / "sheared.ldr"
    ldr.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0.5 0 0 1 0 0 0 1 bwt-box.dat",
                "1 4 0 -30 0 0.707 0 0.707 0 1 0 -0.707 0 0.708 bwt-box.dat",
                "1 4 0 -60 0 2 0 0 0 1 0 0 0 3 bwt-box.dat",
                "1 4 0 -90 0 0.65 0.76 0.11 0.54 -0.56 0.62 0.53 -0.34 -0.77 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(ldr, FIXTURE_LDRAW)
    assert len(model.inst) == 3
    assert sum("sheared matrix" in w for w in model.warnings) == 1


def test_loose_primitives_take_their_own_step(tmp_path: Path) -> None:
    ldr = tmp_path / "loose_steps.ldr"
    ldr.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 16 0 -10 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat",
                "0 STEP",
                "1 1 0 -20 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat",
                "0 STEP",
                "1 4 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 2 0 -40 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(ldr, FIXTURE_LDRAW)
    assert [row[2] for row in model.loose] == [0, 1, 2]
    assert [row[2] for row in model.inst] == [0, 2]
    assert model.max_step == 2


def test_a_model_of_loose_primitives_only_loads_with_steps(tmp_path: Path) -> None:
    ldr = tmp_path / "loose_only.ldr"
    ldr.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat",
                "0 STEP",
                "1 1 0 -20 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(ldr, FIXTURE_LDRAW)
    assert model.inst == []
    assert [row[2] for row in model.loose] == [0, 1]
    assert model.max_step == 1


def test_a_shear_composed_from_a_scaled_submodel_is_skipped(tmp_path: Path) -> None:
    mpd = tmp_path / "composed_shear.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 16 0 0 0 2 0 0 0 1 0 0 0 1 sub.ldr",
                "0 FILE sub.ldr",
                "1 4 0 0 0 0.7071 0 0.7071 0 1 0 -0.7071 0 0.7071 bwt-box.dat",
                "1 2 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert len(model.inst) == 1
    assert model.inst[0][1] == 2
    assert any("sheared matrix on type-1 line, skipping" in w for w in model.warnings)

    identity_ldr = tmp_path / "rotated_only.ldr"
    identity_ldr.write_text(
        "\n".join(
            [
                "1 4 0 0 0 0.7071 0 0.7071 0 1 0 -0.7071 0 0.7071 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    identity_model = load(identity_ldr, FIXTURE_LDRAW)
    assert len(identity_model.inst) == 1
    assert identity_model.warnings == []


def test_a_sheared_loose_primitive_is_kept_with_its_full_matrix(tmp_path: Path) -> None:
    ldr = tmp_path / "sheared_loose.ldr"
    ldr.write_text("1 4 0 0 0 1 0.5 0 0 1 0 0 0 1 bwt-quad.dat\n", encoding="utf-8")
    model = load(ldr, FIXTURE_LDRAW)
    assert len(model.loose) == 1
    assert model.warnings == []
    expected = root_matrix() @ np.array(
        [
            [1.0, 0.5, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    assert np.allclose(model.loose[0][3], expected)


def test_a_loose_primitive_in_a_scaled_submodel_is_kept(tmp_path: Path) -> None:
    mpd = tmp_path / "scaled_sub_loose.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 16 0 0 0 2 0 0 0 1 0 0 0 1 sub.ldr",
                "0 FILE sub.ldr",
                "1 4 0 0 0 0.7071 0 0.7071 0 1 0 -0.7071 0 0.7071 bwt-quad.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert len(model.loose) == 1
    assert not any("sheared matrix" in w for w in model.warnings)


def test_a_skipped_sheared_reference_keeps_its_step_boundary(tmp_path: Path) -> None:
    ldr = tmp_path / "sheared_step.ldr"
    ldr.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "0 STEP",
                "1 4 0 -30 0 1 0.5 0 0 1 0 0 0 1 bwt-box.dat",
                "1 4 0 -60 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(ldr, FIXTURE_LDRAW)
    assert len(model.inst) == 2
    assert [row[2] for row in model.inst] == [0, 1]


def test_a_missing_part_keeps_its_step_boundary(tmp_path: Path) -> None:
    ldr = tmp_path / "missing_step.ldr"
    ldr.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "0 STEP",
                "1 4 0 -30 0 1 0 0 0 1 0 0 0 1 nosuchpart.dat",
                "1 4 0 -60 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        ),
        encoding="utf-8",
    )
    model = load(ldr, FIXTURE_LDRAW)
    assert len(model.inst) == 2
    assert [row[2] for row in model.inst] == [0, 1]
