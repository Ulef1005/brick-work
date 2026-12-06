"""Tests for brickwork.ldraw3d.mesh part geometry and world-space edge extraction."""

from __future__ import annotations

import ast
from pathlib import Path
import shutil

import numpy as np

from brickwork.ldraw3d.load import load, parse_text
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

    box = ms[("bwt-box.dat", 4, False)]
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
    g = ms[("bwt-box.dat", 4, False)].groups[4]
    assert g.indices.shape == (24, 3)


def test_bwt_combo_subpart_transform_and_materials(tmp_path: Path) -> None:
    model = load(FIXTURE_MPD, FIXTURE_LDRAW)
    ms = meshes(model, FIXTURE_LDRAW)
    combo = ms[("bwt-combo.dat", 1, False)]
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
    g4 = nested_ms[("bwt-nested.dat", 1, False)].groups[4]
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

    plain_mesh = ms[("bwt-wedge.dat", plain_inst[1], False)]
    mir_mesh = ms[("bwt-wedge.dat", mirrored_inst[1], True)]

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
