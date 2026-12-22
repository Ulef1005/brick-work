"""Tests for brickwork.ldraw3d.mesh part geometry and world-space edge extraction."""

from __future__ import annotations

import ast
import math
from pathlib import Path
import shutil
import time

import numpy as np
import pytest

import brickwork.ldraw3d.load as load_mod
from brickwork.ldraw3d.load import _sanitize_library_warning, load, parse_text
import brickwork.ldraw3d.mesh as mesh_mod
from brickwork.ldraw3d.mesh import Mesh, MeshGroup, edges, meshes

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "model3d"
FIXTURE_MPD = FIXTURE_DIR / "fixture.mpd"
FIXTURE_LDRAW = FIXTURE_DIR / "ldraw"


def _signed_volume(mesh: Mesh, matrix: np.ndarray) -> float:
    """Compute signed volume of a closed Mesh after applying a 4x4 world matrix."""
    total = 0.0
    r3 = matrix[:3, :3]
    t = matrix[:3, 3]
    for group in mesh.groups.values():
        world = group.positions.astype(np.float64) @ r3.T + t
        tris = world[group.indices]
        total += float(np.sum(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2]))))
    return total / 6.0


def _expected_3efb04f7():
    """Results of mesh.py at 3efb04f7 (before the review rounds), pinned by
    the one-off script described in tests/fixtures/model3d/README.md."""
    return np.load(FIXTURE_DIR / "expected_3efb04f7.npz")


def test_bwt_box_mesh_and_dtypes() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    ms = meshes(model, FIXTURE_LDRAW)

    for mesh in ms.values():
        assert isinstance(mesh, Mesh)
        assert mesh.groups
        for col, group in mesh.groups.items():
            assert isinstance(col, int)
            assert isinstance(group, MeshGroup)
            assert group.positions.dtype == np.float32
            assert group.positions.ndim == 2 and group.positions.shape[1] == 3
            assert group.normals.dtype == np.float32
            assert group.normals.shape == group.positions.shape
            norms = np.linalg.norm(group.normals, axis=1)
            assert np.allclose(norms, 1.0, atol=1e-5)
            assert group.indices.dtype == np.uint32
            assert group.indices.ndim == 2 and group.indices.shape[1] == 3
            assert int(group.indices.max()) < len(group.positions)

    box = ms[("bwt-box.dat", 4, False, False)]
    assert set(box.groups.keys()) == {4}
    g = box.groups[4]
    assert g.indices.shape == (12, 3)
    assert g.positions.shape == (24, 3)
    abs_sorted = np.sort(np.abs(g.normals), axis=1)
    assert np.allclose(abs_sorted, np.array([0.0, 0.0, 1.0], dtype=np.float32), atol=1e-6)


def test_non_certified_box_doubles_faces(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    box_path = lib_copy / "parts" / "bwt-box.dat"
    lines = box_path.read_text(encoding="utf-8").splitlines()
    stripped = [ln for ln in lines if "BFC" not in ln]
    box_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")

    ldr = tmp_path / "box.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-box.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (24, 3)


def test_bwt_combo_subpart_transform_and_materials(tmp_path: Path) -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    ms = meshes(model, FIXTURE_LDRAW)
    combo = ms[("bwt-combo.dat", 1, False, False)]
    assert set(combo.groups.keys()) == {1, 43}
    assert combo.groups[1].indices.shape == (12, 3)

    g43 = combo.groups[43]
    assert g43.indices.shape == (2, 3)
    # Subpart s\bwt-combo-s01.dat is placed at offset (30, 0, 0) with 90 deg Y rotation.
    sub_parsed = parse_text(
        (FIXTURE_LDRAW / "parts" / "s" / "bwt-combo-s01.dat").read_text(encoding="utf-8"),
        "s/bwt-combo-s01.dat",
        lambda _a, _b: None,
    )
    combo_parsed = parse_text(
        (FIXTURE_LDRAW / "parts" / "bwt-combo.dat").read_text(encoding="utf-8"),
        "bwt-combo.dat",
        lambda _a, _b: None,
    )
    sub_ref = next(s for s in combo_parsed.subs if s.name.endswith("bwt-combo-s01.dat"))
    raw_pts = sub_parsed.fv[0, : sub_parsed.fnv[0]]
    expected_pts = (raw_pts @ sub_ref.M[:3, :3].T) + sub_ref.M[:3, 3]
    for pt in g43.positions:
        assert np.min(np.linalg.norm(expected_pts - pt, axis=1)) < 1e-4
    assert float(g43.positions[:, 0].min()) >= 20.0

    # Also verify non-primitive nested Part reference bakes its reference-line transform.
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    nested = lib_copy / "parts" / "bwt-nested.dat"
    nested.write_text(
        "\n".join(
            [
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "1 4 50 10 0 0 0 1 0 1 0 -1 0 0 bwt-box.dat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "nested.ldr"
    ldr.write_text("1 1 0 0 0 1 0 0 0 1 0 0 0 1 bwt-nested.dat\n", encoding="utf-8")
    nested_model = load(ldr, lib_copy)
    nested_ms = meshes(nested_model, lib_copy)
    g4 = nested_ms[("bwt-nested.dat", 1, False, False)].groups[4]
    assert np.allclose(g4.positions.mean(axis=0), np.array([50.0, 10.0, 0.0]), atol=1e-4)


def test_mirrored_wedge_outward_winding() -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    ms = meshes(model, FIXTURE_LDRAW)

    plain_inst = next(
        row for row in model.inst if model.parts[row[0]] == "bwt-wedge.dat" and not row[6]
    )
    mirrored_inst = next(
        row for row in model.inst if model.parts[row[0]] == "bwt-wedge.dat" and row[6]
    )

    plain_mesh = ms[("bwt-wedge.dat", plain_inst[1], False, False)]
    mir_mesh = ms[("bwt-wedge.dat", mirrored_inst[1], True, False)]

    assert _signed_volume(plain_mesh, np.eye(4)) > 0.0
    assert _signed_volume(mir_mesh, np.eye(4)) < 0.0
    assert _signed_volume(plain_mesh, plain_inst[5]) > 0.0
    assert _signed_volume(mir_mesh, mirrored_inst[5]) > 0.0


def test_edges_box_and_dedup(tmp_path: Path) -> None:
    single = tmp_path / "single.ldr"
    single.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n", encoding="utf-8")
    single_model = load(single, FIXTURE_LDRAW)
    single_edges = edges(single_model, FIXTURE_LDRAW)
    total_single = sum(len(segs) for lst in single_edges.values() for _, segs in lst)
    assert total_single == 12
    for lst in single_edges.values():
        for step, segs in lst:
            assert step == 0
            assert segs.dtype == np.float32
            assert segs.ndim == 3 and segs.shape[1:] == (2, 3)

    # Two boxes sharing one edge (along x=10, y=-10) across steps 0 and 1.
    one_shared = tmp_path / "one_shared.ldr"
    one_shared.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "0 STEP",
                "1 4 20 -20 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    one_shared_edges = edges(load(one_shared, FIXTURE_LDRAW), FIXTURE_LDRAW)
    assert len(one_shared_edges) == 1
    step_chunks = next(iter(one_shared_edges.values()))
    assert [s for s, _ in step_chunks] == [0, 1]
    assert len(step_chunks[0][1]) == 12
    assert len(step_chunks[1][1]) == 11

    # Two adjacent boxes sharing a face (4 edges) at the same step.
    face_shared = tmp_path / "face_shared.ldr"
    face_shared.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "1 4 20 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    face_shared_edges = edges(load(face_shared, FIXTURE_LDRAW), FIXTURE_LDRAW)
    assert sum(len(segs) for lst in face_shared_edges.values() for _, segs in lst) == 20

    # Fixture edges: check types, ascending steps, and no duplicate segments.
    fixture_model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    fixture_edges = edges(fixture_model, FIXTURE_LDRAW)
    assert fixture_edges
    for col, lst in fixture_edges.items():
        assert isinstance(col, int)
        steps = [step for step, _ in lst]
        assert steps == sorted(steps) and len(steps) == len(set(steps))
        for step, segs in lst:
            assert 0 <= step <= fixture_model.max_step
            assert segs.dtype == np.float32
            assert segs.ndim == 3 and segs.shape[1:] == (2, 3) and len(segs) > 0


def test_mesh_module_imports_nothing_from_brickwork() -> None:
    mesh_path = REPO_ROOT / "brickwork" / "ldraw3d" / "mesh.py"
    tree = ast.parse(mesh_path.read_text(encoding="utf-8"), filename=str(mesh_path))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith("brickwork")
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module is not None:
                assert not node.module.startswith("brickwork")
            elif node.level > 1:
                raise AssertionError("Relative import escapes ldraw3d package")


def test_embedded_mpd_part_meshes_and_edges(tmp_path: Path, monkeypatch) -> None:
    mpd = tmp_path / "embedded.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-local.dat",
                "0 STEP",
                "1 1 30 0 0 1 0 0 0 1 0 0 0 1 bwt-local.dat",
                "0 FILE bwt-local.dat",
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "3 16 0 0 0 10 0 0 0 10 0",
                "3 16 0 0 0 0 10 0 0 0 10",
                "2 24 0 0 0 10 0 0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert model.loader is not None
    assert "loader=" not in repr(model)

    def _no_new_loader(*_a, **_kw):
        raise AssertionError("meshes()/edges() must reuse model.loader")

    monkeypatch.setattr(mesh_mod, "Loader", _no_new_loader)
    ms = meshes(model, FIXTURE_LDRAW)
    assert ("bwt-local.dat", 4, False, False) in ms
    assert ("bwt-local.dat", 1, False, False) in ms
    assert ms[("bwt-local.dat", 4, False, False)].groups[4].indices.shape == (2, 3)
    assert ms[("bwt-local.dat", 1, False, False)].groups[1].indices.shape == (2, 3)

    es = edges(model, FIXTURE_LDRAW)
    assert sum(len(segs) for lst in es.values() for _, segs in lst) == 2


def test_non_certified_box_without_edges_unit_normals(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    box_path = lib_copy / "parts" / "bwt-box.dat"
    lines = box_path.read_text(encoding="utf-8").splitlines()
    stripped = [ln for ln in lines if "BFC" not in ln and not ln.lstrip().startswith("2 ")]
    box_path.write_text("\n".join(stripped) + "\n", encoding="utf-8")

    ldr = tmp_path / "box.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-box.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (24, 3)
    norms = np.linalg.norm(g.normals, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)


def test_missing_part_and_no_faces_warnings(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-wedge.dat").unlink()

    model = load(FIXTURE_MPD, lib_copy)
    ms = meshes(model, lib_copy)
    assert not any(k[0] == "bwt-wedge.dat" for k in ms)
    assert any("bwt-wedge.dat" in w for w in model.warnings)

    count_before = len(model.warnings)
    edges(model, lib_copy)
    assert len(model.warnings) == len(set(model.warnings))
    assert len(model.warnings) >= count_before

    empty_part = lib_copy / "parts" / "bwt-lines-only.dat"
    empty_part.write_text("0 !LDRAW_ORG Part\n2 24 0 0 0 10 0 0\n", encoding="utf-8")
    ldr = tmp_path / "lines_only.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-lines-only.dat\n", encoding="utf-8")
    m2 = load(ldr, lib_copy)
    ms2 = meshes(m2, lib_copy)
    assert ms2 == {}
    assert any("bwt-lines-only.dat" in w for w in m2.warnings)


def test_edges_does_not_run_build_mesh_or_smoothing(monkeypatch) -> None:
    def _boom(*_a, **_kw):
        raise AssertionError("edges() must not run build_mesh or smooth_normals")

    monkeypatch.setattr(mesh_mod, "build_mesh", _boom)
    monkeypatch.setattr(mesh_mod, "smooth_normals", _boom)
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    es = edges(model, FIXTURE_LDRAW)
    assert es


def test_face_budget_exceeded_raises_value_error(tmp_path: Path, monkeypatch) -> None:
    assert mesh_mod.MAX_FACES == 20_000_000
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "p" / "bwt-leaf.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 0 0 0 1 0 0 0 1 0\n",
        encoding="utf-8",
    )
    for level in range(4):
        child = "bwt-leaf.dat" if level == 0 else f"bwt-lvl{level - 1}.dat"
        (lib_copy / "p" / f"bwt-lvl{level}.dat").write_text(
            "\n".join(
                [
                    "0 !LDRAW_ORG Primitive",
                    "0 BFC CERTIFY CCW",
                    f"1 16 0 0 0 1 0 0 0 1 0 0 0 1 {child}",
                    f"1 16 1 0 0 1 0 0 0 1 0 0 0 1 {child}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
    (lib_copy / "parts" / "bwt-chain.dat").write_text(
        "0 !LDRAW_ORG Part\n0 BFC CERTIFY CCW\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-lvl3.dat\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "chain.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-chain.dat\n", encoding="utf-8")

    monkeypatch.setattr(mesh_mod, "MAX_FACES", 10)
    model = load(ldr, lib_copy)
    with pytest.raises(ValueError, match="bwt-chain.dat"):
        meshes(model, lib_copy)
    assert any("MAX_FACES" in w for w in model.warnings)


def test_degenerate_faces_dropped_with_warning(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-degen.dat").write_text(
        "\n".join(
            [
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "3 16 0 0 0 5 0 0 10 0 0",
                "4 16 0 0 0 10 0 0 10 0 0 0 10 0",
                "3 16 0 0 0 10 0 0 0 10 0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "degen.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-degen.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-degen.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (2, 3)
    assert np.allclose(np.linalg.norm(g.normals, axis=1), 1.0, atol=1e-5)
    assert sum("degenerate" in w.lower() for w in model.warnings) == 1


def test_primitive_subline_colour_24_inherits_parent(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "p" / "bwt-tri.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 0 0 0 10 0 0 0 10 0\n",
        encoding="utf-8",
    )
    (lib_copy / "parts" / "bwt-col24.dat").write_text(
        "0 !LDRAW_ORG Part\n0 BFC CERTIFY CCW\n1 24 0 0 0 1 0 0 0 1 0 0 0 1 bwt-tri.dat\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "col24.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-col24.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    assert set(ms[("bwt-col24.dat", 4, False, False)].groups.keys()) == {4}


def test_coincident_quad_chain_12_levels_fast(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "p" / "bwt-qleaf.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n4 16 0 0 0 10 0 0 10 10 0 0 10 0\n",
        encoding="utf-8",
    )
    for level in range(12):
        child = "bwt-qleaf.dat" if level == 0 else f"bwt-qlvl{level - 1}.dat"
        (lib_copy / "p" / f"bwt-qlvl{level}.dat").write_text(
            "\n".join(
                [
                    "0 !LDRAW_ORG Primitive",
                    "0 BFC CERTIFY CCW",
                    f"1 16 0 0 0 1 0 0 0 1 0 0 0 1 {child}",
                    f"1 16 0 0 0 1 0 0 0 1 0 0 0 1 {child}",
                ]
            )
            + "\n",
            encoding="utf-8",
        )
    (lib_copy / "parts" / "bwt-qchain.dat").write_text(
        "0 !LDRAW_ORG Part\n0 BFC CERTIFY CCW\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-qlvl11.dat\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "qchain.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-qchain.dat\n", encoding="utf-8")

    t0 = time.monotonic()
    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    g = ms[("bwt-qchain.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (8192, 3)
    assert np.allclose(np.linalg.norm(g.normals, axis=1), 1.0, atol=1e-5)


def test_three_faces_sharing_edge_matches_3efb04f7(tmp_path: Path) -> None:
    exp = _expected_3efb04f7()
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-three.dat").write_text(
        "\n".join(
            [
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "3 16 0 0 0 10 0 0 5 10 0",
                "3 16 10 0 0 0 0 0 5 8 6",
                "3 16 0 0 0 10 0 0 5 8 -6",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "three.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-three.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    new_ms = meshes(model, lib_copy)

    assert list(new_ms.keys()) == [("bwt-three.dat", 4, False, False)]
    new_g = new_ms[("bwt-three.dat", 4, False, False)].groups[4]
    assert np.array_equal(new_g.positions, exp["three_positions"])
    assert np.array_equal(new_g.normals, exp["three_normals"])
    assert np.array_equal(new_g.indices, exp["three_indices"])


def test_edges_fixture_matches_3efb04f7(tmp_path: Path) -> None:
    exp = _expected_3efb04f7()
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    new_es = edges(model, FIXTURE_LDRAW)

    assert list(new_es.keys()) == exp["edges_codes"].tolist()
    for col in new_es:
        steps = exp[f"edges_{col}_steps"].tolist()
        assert [step for step, _ in new_es[col]] == steps
        for i, (_, segs) in enumerate(new_es[col]):
            old = exp[f"edges_{col}_{i}"]
            assert segs.dtype == old.dtype
            assert np.array_equal(segs, old)


def test_embedded_mpd_ldr_part_meshes_and_edges(tmp_path: Path) -> None:
    mpd = tmp_path / "embedded_ldr.mpd"
    mpd.write_text(
        "\n".join(
            [
                "0 FILE main.ldr",
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-local.ldr",
                "0 STEP",
                "1 1 30 0 0 1 0 0 0 1 0 0 0 1 bwt-local.ldr",
                "0 FILE bwt-local.ldr",
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "3 16 0 0 0 10 0 0 0 10 0",
                "3 16 0 0 0 0 10 0 0 0 10",
                "2 24 0 0 0 10 0 0",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    model = load(mpd, FIXTURE_LDRAW)
    assert model.parts == ["bwt-local.ldr"]

    ms = meshes(model, FIXTURE_LDRAW)
    assert ("bwt-local.ldr", 4, False, False) in ms
    assert ("bwt-local.ldr", 1, False, False) in ms
    assert ms[("bwt-local.ldr", 4, False, False)].groups[4].indices.shape == (2, 3)
    assert ms[("bwt-local.ldr", 1, False, False)].groups[1].indices.shape == (2, 3)

    es = edges(model, FIXTURE_LDRAW)
    assert sum(len(segs) for lst in es.values() for _, segs in lst) == 2


def test_quad_with_v3_eq_v0_keeps_one_triangle_and_warns(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-qv3.dat").write_text(
        "0 !LDRAW_ORG Part\n0 BFC CERTIFY CCW\n4 16 0 0 0 10 0 0 0 10 0 0 0 0\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "qv3.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-qv3.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-qv3.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (1, 3)
    assert np.allclose(np.linalg.norm(g.normals, axis=1), 1.0, atol=1e-5)
    assert sum("degenerate" in w.lower() and "1" in w for w in model.warnings) == 1
    assert not any(str(tmp_path) in w or w.startswith("/") for w in model.warnings)


def test_check_sub_includes_colour_24_matches_3efb04f7(tmp_path: Path) -> None:
    exp = _expected_3efb04f7()
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "p" / "bwt-sub16.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 0 0 0 10 0 0 5 10 0\n",
        encoding="utf-8",
    )
    (lib_copy / "p" / "bwt-sub24.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 10 0 0 0 0 0 5 8 6\n2 24 -5 0 0 15 0 0\n",
        encoding="utf-8",
    )
    (lib_copy / "parts" / "bwt-subpath.dat").write_text(
        "\n".join(
            [
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "1 16 0 0 0 1 0 0 0 1 0 0 0 1 bwt-sub16.dat",
                "1 24 0 0 0 1 0 0 0 1 0 0 0 1 bwt-sub24.dat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "subpath.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-subpath.dat\n", encoding="utf-8")

    new_flat = mesh_mod._GeometryCache(lib_copy).flat("bwt-subpath.dat")
    assert new_flat.fm == {"16", "24"}

    new_built = mesh_mod.build_mesh(new_flat)
    assert np.array_equal(new_built.pos, exp["subpath_pos"])
    assert np.array_equal(new_built.nor, exp["subpath_nor"])

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    assert set(ms[("bwt-subpath.dat", 4, False, False)].groups.keys()) == {4}


def test_uncertified_quad_with_diagonal_v3_gives_unit_normals(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-diag.dat").write_text(
        "0 !LDRAW_ORG Part\n4 16 0 0 0 10 0 0 10 10 0 5 5 0\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "diag.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-diag.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-diag.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (2, 3)
    norms = np.linalg.norm(g.normals, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-5)


def test_uncertified_curved_part_negates_smoothed_normals_on_twins(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    angles = [i * math.radians(30.0) for i in range(5)]
    lines = ["0 !LDRAW_ORG Part"]
    for i in range(4):
        x0, z0 = 10.0 * math.cos(angles[i]), 10.0 * math.sin(angles[i])
        x1, z1 = 10.0 * math.cos(angles[i + 1]), 10.0 * math.sin(angles[i + 1])
        lines.append(
            f"4 16 {x0:.6f} 0 {z0:.6f} {x0:.6f} 10 {z0:.6f} {x1:.6f} 10 {z1:.6f} {x1:.6f} 0 {z1:.6f}"
        )
    (lib_copy / "parts" / "bwt-curved.dat").write_text("\n".join(lines) + "\n", encoding="utf-8")
    ldr = tmp_path / "curved.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-curved.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-curved.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (16, 3)

    tris = g.positions[g.indices]
    norms = g.normals[g.indices]
    gn = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    unit_gn = gn / np.linalg.norm(gn, axis=1)[:, None]
    centroids = tris.mean(axis=1)
    radial = np.stack([centroids[:, 0], np.zeros(len(centroids)), centroids[:, 2]], axis=1)
    front = np.sum(unit_gn * radial, axis=1) > 0.0
    back = ~front
    assert int(np.count_nonzero(front)) == 8
    assert int(np.count_nonzero(back)) == 8
    assert not np.allclose(norms[front], unit_gn[front][:, None, :], atol=1e-3)

    front_by_pos: dict[tuple[float, float, float], np.ndarray] = {}
    for pos, nor in zip(tris[front].reshape(-1, 3), norms[front].reshape(-1, 3)):
        front_by_pos[tuple(pos.tolist())] = nor
    for pos, nor in zip(tris[back].reshape(-1, 3), norms[back].reshape(-1, 3)):
        key = tuple(pos.tolist())
        assert key in front_by_pos
        assert np.allclose(nor, -front_by_pos[key], atol=1e-6)


def test_quad_with_v3_eq_v1_gives_face_normals(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-qv3v1.dat").write_text(
        "\n".join(
            [
                "0 !LDRAW_ORG Part",
                "0 BFC CERTIFY CCW",
                "4 16 0 0 0 10 0 0 10 10 0 10 0 0",
                "3 16 0 0 0 10 0 0 5 -5 10",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "qv3v1.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-qv3v1.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    g = ms[("bwt-qv3v1.dat", 4, False, False)].groups[4]
    assert g.indices.shape == (3, 3)
    norms = np.linalg.norm(g.normals, axis=1)
    assert np.allclose(norms, 1.0, atol=1e-6)
    # The quad's v1->v2 and v2->v3 edges are reverses within the same face (v3 == v1).
    # Skipping self-pairing (oi == ti) keeps corner 1 unsmoothed at fn_quad and prevents
    # double-accumulating fn_quad onto the shared v0-v1 accumulator at corner 3.
    fn_quad = np.array([0.0, 0.0, 1.0], dtype=np.float64)
    fn_tri_raw = np.array([0.0, -100.0, -50.0], dtype=np.float64)
    fn_tri = fn_tri_raw / np.linalg.norm(fn_tri_raw)
    shared = (fn_quad + fn_tri) / np.linalg.norm(fn_quad + fn_tri)
    expected_tri_normals = np.array(
        [
            [shared, fn_quad, fn_quad],
            [shared, fn_quad, shared],
            [shared, shared, fn_tri],
        ],
        dtype=np.float32,
    )
    assert np.allclose(g.normals[g.indices], expected_tri_normals, atol=1e-6)


def test_sanitize_library_warning_whole_prefixes_and_unreadable_part(
    tmp_path: Path, monkeypatch
) -> None:
    assert (
        _sanitize_library_warning("lib/LDConfig.ldr:3: unknown lib colour in mylib/a", Path("lib"))
        == "LDConfig.ldr:3: unknown lib colour in mylib/a"
    )
    assert (
        _sanitize_library_warning(
            "/x/ldraw/LDConfig.ldr:3: see /x/ldraw2/LDConfig.ldr", Path("/x/ldraw")
        )
        == "LDConfig.ldr:3: see /x/ldraw2/LDConfig.ldr"
    )

    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    real_read = load_mod.read_ldraw_text

    def _fail_part(path: Path) -> str:
        if Path(path).name == "bwt-box.dat":
            raise PermissionError(13, "Permission denied")
        return real_read(path)

    monkeypatch.setattr(load_mod, "read_ldraw_text", _fail_part)
    ldr = tmp_path / "unreadable.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n", encoding="utf-8")
    model = load(ldr, lib_copy)
    assert any("Unreadable part file: parts/bwt-box.dat" in w for w in model.warnings)
    assert not any(str(lib_copy) in w for w in model.warnings)


def test_fetch_path_48_and_8_subpaths(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "p" / "48").mkdir(parents=True)
    (lib_copy / "p" / "48" / "bwt-hi.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 0 0 0 10 0 0 0 10 0\n",
        encoding="utf-8",
    )
    (lib_copy / "parts" / "48").mkdir(parents=True)
    (lib_copy / "parts" / "48" / "bwt-hi-part.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 0 0 0 10 0 0 0 10 0\n",
        encoding="utf-8",
    )
    (lib_copy / "parts" / "8").mkdir(parents=True)
    (lib_copy / "parts" / "8" / "bwt-lo.dat").write_text(
        "0 !LDRAW_ORG Primitive\n0 BFC CERTIFY CCW\n3 16 0 0 0 10 0 0 0 10 0\n",
        encoding="utf-8",
    )
    (lib_copy / "parts" / "bwt-usehi.dat").write_text(
        "0 !LDRAW_ORG Part\n0 BFC CERTIFY CCW\n1 16 0 0 0 1 0 0 0 1 0 0 0 1 48\\bwt-hi.dat\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "hi.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-usehi.dat\n", encoding="utf-8")

    model = load(ldr, lib_copy)
    ms = meshes(model, lib_copy)
    assert ms[("bwt-usehi.dat", 4, False, False)].groups[4].indices.shape == (1, 3)
    assert model.warnings == []
    assert model.loader is not None
    assert model.loader.fetch_path("48\\bwt-hi.dat") == "p/48/bwt-hi.dat"
    assert model.loader.fetch_path("48\\bwt-hi-part.dat") == "parts/48/bwt-hi-part.dat"
    assert model.loader.fetch_path("p/48/bwt-hi-part.dat") == "parts/48/bwt-hi-part.dat"
    assert model.loader.fetch_path("8\\bwt-lo.dat") == "parts/8/bwt-lo.dat"


def test_degenerate_quad_reversing_a_triangle_keeps_unit_normals(tmp_path: Path) -> None:
    lib_copy = tmp_path / "ldraw"
    shutil.copytree(FIXTURE_LDRAW, lib_copy)
    (lib_copy / "parts" / "bwt-flip.dat").write_text(
        "0 !LDRAW_ORG Part\n0 BFC CERTIFY CCW\n"
        "4 16 0 0 0 10 0 0 0 10 0 0 10 0\n"
        "3 16 0 10 0 10 0 0 0 0 0\n",
        encoding="utf-8",
    )
    ldr = tmp_path / "flip.ldr"
    ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-flip.dat\n", encoding="utf-8")
    g = meshes(load(ldr, lib_copy), lib_copy)[("bwt-flip.dat", 4, False, False)].groups[4]
    assert np.allclose(np.linalg.norm(g.normals, axis=1), 1.0, atol=1e-5)


def test_invertnext_part_gets_its_own_batch_with_negated_normals(tmp_path: Path) -> None:
    path = tmp_path / "inv.ldr"
    path.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "0 BFC INVERTNEXT",
                "1 4 0 -30 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    ms = meshes(load(path, FIXTURE_LDRAW), FIXTURE_LDRAW)
    assert set(ms) == {("bwt-box.dat", 4, False, False), ("bwt-box.dat", 4, True, True)}
    plain = ms[("bwt-box.dat", 4, False, False)].groups[4]
    inv = ms[("bwt-box.dat", 4, True, True)].groups[4]
    assert np.array_equal(inv.positions, plain.positions)
    assert np.array_equal(inv.normals, -plain.normals)
    assert np.array_equal(inv.indices, plain.indices[:, [0, 2, 1]])


def test_a_mirror_instance_mesh_is_unchanged_by_invertnext_support(tmp_path: Path) -> None:
    mir_path = tmp_path / "mir.ldr"
    mir_path.write_text("1 1 0 0 0 -1 0 0 0 1 0 0 0 1 bwt-wedge.dat\n", encoding="utf-8")
    mir_ms = meshes(load(mir_path, FIXTURE_LDRAW), FIXTURE_LDRAW)
    assert set(mir_ms) == {("bwt-wedge.dat", 1, True, False)}

    inv_path = tmp_path / "mir_inv.ldr"
    inv_path.write_text(
        "\n".join(
            [
                "0 BFC INVERTNEXT",
                "1 1 0 0 0 -1 0 0 0 1 0 0 0 1 bwt-wedge.dat",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    inv_ms = meshes(load(inv_path, FIXTURE_LDRAW), FIXTURE_LDRAW)
    assert set(inv_ms) == {("bwt-wedge.dat", 1, False, True)}

    plain_path = tmp_path / "plain.ldr"
    plain_path.write_text("1 1 0 0 0 1 0 0 0 1 0 0 0 1 bwt-wedge.dat\n", encoding="utf-8")
    plain_ms = meshes(load(plain_path, FIXTURE_LDRAW), FIXTURE_LDRAW)
    assert set(plain_ms) == {("bwt-wedge.dat", 1, False, False)}

    inv_mesh = inv_ms[("bwt-wedge.dat", 1, False, True)]
    plain_mesh = plain_ms[("bwt-wedge.dat", 1, False, False)]
    assert set(inv_mesh.groups) == set(plain_mesh.groups)
    for col, plain_g in plain_mesh.groups.items():
        inv_g = inv_mesh.groups[col]
        assert np.array_equal(inv_g.positions, plain_g.positions)
        assert np.array_equal(inv_g.normals, -plain_g.normals)
        assert np.array_equal(inv_g.indices, plain_g.indices)
