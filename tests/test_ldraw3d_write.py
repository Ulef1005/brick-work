"""#1168 slice 5: the converter writes the GLB, its .gz and the .bw.json sidecar (rules 1 to 10)."""

from __future__ import annotations

import dataclasses
import errno
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from brickwork.ldraw3d import CONVERTER_VERSION, Stats, convert
from brickwork.ldraw3d import __main__ as main_mod
from brickwork.ldraw3d import write as write_mod
from brickwork.ldraw3d.__main__ import main as cli_main
from brickwork.ldraw3d.load import load, m4_compose
from brickwork.ldraw3d.mesh import edges, meshes

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ldraw3d_glbread import Glb  # noqa: E402

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "model3d"
MODEL = FIXTURE_DIR / "fixture.mpd"
LDRAW = FIXTURE_DIR / "ldraw"
SUFFIXES = (".glb", ".glb.gz", ".bw.json")
CREDIT = {"author": "A. Builder", "licence": "CC BY 4.0", "omr": "https://library.ldraw.org/omr/set/bwt-1"}
RELEASE = "2026-01"
# Half a 14-bit step plus the bit-replication error of a normalised int16 read back as x / 32767.
POS_TOL = 0.5 / 8191 + 1.0 / 32767
REMAKE = (
    "python -m brickwork.ldraw3d tests/fixtures/model3d/fixture.mpd tests/fixtures/model3d/ldraw "
    "tests/fixtures/model3d fixture"
)


def _read(out: Path, name: str = "fixture") -> SimpleNamespace:
    glb_bytes = (out / f"{name}.glb").read_bytes()
    side_text = (out / f"{name}.bw.json").read_text(encoding="utf-8")
    glb = Glb(glb_bytes)
    return SimpleNamespace(
        out=out,
        glb_bytes=glb_bytes,
        gz_bytes=(out / f"{name}.glb.gz").read_bytes(),
        side_text=side_text,
        side=json.loads(side_text),
        glb=glb,
        js=glb.j,
        bw=glb.j["scenes"][glb.j["scene"]]["extras"]["bw"],
    )


@pytest.fixture(scope="module")
def converted(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    out = tmp_path_factory.mktemp("converted")
    stats = convert(MODEL, LDRAW, out, "fixture", library_release=RELEASE, credit=CREDIT)
    res = _read(out)
    res.stats = stats
    return res


@pytest.fixture(scope="module")
def slice4() -> SimpleNamespace:
    model = load(MODEL, LDRAW)
    return SimpleNamespace(model=model, meshes=meshes(model, LDRAW), edges=edges(model, LDRAW))


def _batch_nodes(js: dict) -> list[dict]:
    return [n for n in js["nodes"] if n["name"].startswith("batch-")]


def _edge_nodes(js: dict) -> list[dict]:
    return [n for n in js["nodes"] if n["name"].startswith("edge-")]


def _loose_nodes(js: dict) -> list[dict]:
    return [n for n in js["nodes"] if n["name"].startswith("loose-")]


def _volume(positions: list[np.ndarray]) -> tuple[np.ndarray, float]:
    allpos = np.concatenate(positions).astype(np.float64)
    lo = allpos.min(axis=0)
    hi = allpos.max(axis=0)
    return lo + (hi - lo) / 2, float(np.max((hi - lo) / 2))


def _match_triangles(idx: np.ndarray, pos: np.ndarray, want: np.ndarray) -> np.ndarray:
    """Rotate each decoded triangle's corners to line up with the expected corners.

    meshopt's index codec keeps every triangle and its winding but may start it at another corner
    (a cyclic rotation), so corners are compared per triangle up to rotation, never mirrored.
    """
    tri = idx.reshape(-1, 3)
    want3 = want.reshape(-1, 3, 3)
    rots = np.stack([np.roll(tri, -r, axis=1) for r in range(3)])
    err = np.stack([np.abs(pos[rot] - want3).max(axis=(1, 2)) for rot in rots])
    best = err.argmin(axis=0)
    return rots[best, np.arange(len(tri))].reshape(-1)


def test_fixture_converts_to_five_batches_one_mirrored_rule_1(converted: SimpleNamespace) -> None:
    st = converted.stats
    assert isinstance(st, Stats)
    assert (st.instances, st.batches, st.max_step) == (8, 5, 3)
    assert st.converter_version == CONVERTER_VERSION == 5
    assert isinstance(st.warnings, list)
    assert sorted(os.listdir(converted.out)) == [".fixture.lock", "fixture.bw.json", "fixture.glb", "fixture.glb.gz"]
    bw = converted.bw
    assert len(bw["batches"]) == 5
    assert [b["mirrored"] for b in bw["batches"]].count(True) == 1
    js = converted.js
    assert set(js["extensionsUsed"]) == {"EXT_mesh_gpu_instancing", "EXT_meshopt_compression", "KHR_mesh_quantization"}
    assert set(js["extensionsRequired"]) == {"EXT_meshopt_compression", "KHR_mesh_quantization"}
    triangles = 0
    for b, node in zip(bw["batches"], _batch_nodes(js)):
        prims = js["meshes"][node["mesh"]]["primitives"]
        triangles += sum(js["accessors"][p["indices"]]["count"] // 3 for p in prims) * len(b["inst"])
    assert len(_batch_nodes(js)) == 5
    loose = sum(js["accessors"][js["meshes"][n["mesh"]]["primitives"][0]["indices"]]["count"] // 3 for n in _loose_nodes(js))
    assert st.triangles == triangles + loose > loose > 0


def test_extras_bw_equals_sidecar_rule_2(converted: SimpleNamespace) -> None:
    assert converted.bw == converted.side
    assert converted.side_text == json.dumps(converted.side, separators=(",", ":"), sort_keys=True) + "\n"
    assert list(converted.side) == sorted(
        ["parts", "subs", "places", "maxStep", "inst", "batches", "lines", "loose", "credit", "source_sha256"]
    )


def test_batch_rows_rise_and_step_ends_rule_3(converted: SimpleNamespace) -> None:
    bw = converted.bw
    n_steps = bw["maxStep"] + 1
    seen: list[int] = []
    for b in bw["batches"]:
        rows = b["inst"]
        assert rows == sorted(rows) and len(set(rows)) == len(rows)
        ends = b["stepEnd"]
        assert len(ends) == n_steps
        assert all(x <= y for x, y in zip(ends, ends[1:]))
        assert ends[-1] == len(rows)
        for j, r in enumerate(rows):
            row = bw["inst"][r]
            assert (row[0], row[1]) == (b["part"], b["colour"])
            assert sum(1 for s in ends if s <= j) == row[2]
        seen += rows
    assert sorted(seen) == list(range(len(bw["inst"])))
    for line in bw["lines"]:
        ends = line["stepEnd"]
        assert len(ends) == n_steps
        assert all(x <= y for x, y in zip(ends, ends[1:]))
        assert ends[-1] > 0 and line["cond"] is False and line["dups"] >= 0


def test_decoded_glb_matches_meshes_edges_and_matrices_rule_4(converted: SimpleNamespace, slice4: SimpleNamespace) -> None:
    glb, js, bw = converted.glb, converted.js, converted.bw
    model = slice4.model
    nodes = _batch_nodes(js)
    assert len(nodes) == len(bw["batches"]) == len(slice4.meshes)
    for b, node in zip(bw["batches"], nodes):
        mesh = slice4.meshes[(bw["parts"][b["part"]], b["colour"], b["mirrored"], False)]  # the fixture has no INVERTNEXT
        groups = list(mesh.groups.items())
        prims = js["meshes"][node["mesh"]]["primitives"]
        assert len(prims) == len(groups)
        off, scale = _volume([g.positions for _, g in groups])
        for (colour, group), prim in zip(groups, prims):
            assert prim["mode"] == 4
            code = js["materials"][prim["material"]]["extras"]["code"]
            assert code == "-1" or int(code) == colour
            corners = group.indices.reshape(-1).astype(np.int64)
            idx = glb.acc(prim["indices"]).astype(np.int64)
            assert len(idx) == len(corners)
            pos = glb.acc(prim["attributes"]["POSITION"])
            want = (group.positions[corners].astype(np.float64) - off) / scale
            idx = _match_triangles(idx, pos, want)
            assert np.abs(pos[idx] - want).max() <= POS_TOL
            nor = glb.acc(prim["attributes"]["NORMAL"]).astype(np.float64)[idx]
            nor /= np.linalg.norm(nor, axis=1)[:, None]
            assert np.einsum("ij,ij->i", nor, group.normals[corners].astype(np.float64)).min() >= 0.999
        tt, rq, ss = glb.instances(js["nodes"].index(node))
        assert len(tt) == len(rq) == len(ss) == len(b["inst"])
        tm = np.eye(4)
        tm[:3, 3] = off
        tm[0, 0] = tm[1, 1] = tm[2, 2] = scale
        for k, r in enumerate(b["inst"]):
            part, colour, step, _sub, _place, matrix, mirrored = model.inst[r]
            assert (part, colour, mirrored) == (b["part"], b["colour"], b["mirrored"])
            want_m = matrix @ tm
            got = m4_compose(tuple(map(float, tt[k])), tuple(map(float, rq[k])), tuple(map(float, ss[k])))
            assert np.abs(got - want_m).max() <= 1e-4 * np.abs(want_m).max()
    edge_nodes = _edge_nodes(js)
    assert len(edge_nodes) == len(slice4.edges) == len(bw["lines"]) > 0
    for node, (colour, chunks), line in zip(edge_nodes, slice4.edges.items(), bw["lines"]):
        prim = js["meshes"][node["mesh"]]["primitives"][0]
        assert prim["mode"] == 1
        idx = glb.acc(prim["indices"]).astype(np.int64)
        scale = node["scale"][0]
        world = glb.acc(prim["attributes"]["POSITION"])[idx] * scale + np.array(node["translation"])
        want = np.concatenate([segs for _, segs in chunks]).reshape(-1, 3).astype(np.float64)
        assert world.shape == want.shape
        assert np.abs(world - want).max() <= POS_TOL * scale + 1e-5
        assert line["stepEnd"][-1] == len(want)


def test_gz_unpacks_to_the_glb_with_mtime_zero_rule_5(converted: SimpleNamespace) -> None:
    gz = converted.gz_bytes
    assert gz[:3] == b"\x1f\x8b\x08"
    assert gz[3] & 0x08 == 0, "the gzip header must not carry a file name"
    assert int.from_bytes(gz[4:8], "little") == 0
    assert gz[8] == 2, "level 9 (XFL = 2)"
    assert gzip.decompress(gz) == converted.glb_bytes


def test_two_conversions_are_byte_identical_rule_6(tmp_path: Path, converted: SimpleNamespace) -> None:
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
        convert(MODEL, LDRAW, tmp_path / sub, "fixture", library_release=RELEASE, credit=dict(CREDIT))
    for suffix in SUFFIXES:
        a = (tmp_path / "a" / f"fixture{suffix}").read_bytes()
        assert a == (tmp_path / "b" / f"fixture{suffix}").read_bytes()
        assert a == (converted.out / f"fixture{suffix}").read_bytes()


def test_without_credit_the_table_has_an_empty_credit_and_no_copyright(tmp_path: Path) -> None:
    convert(MODEL, LDRAW, tmp_path, "plain")
    res = _read(tmp_path, "plain")
    assert res.bw["credit"] == {} and res.side == res.bw
    assert "copyright" not in res.js["asset"]


def test_golden_checked_in_files_rule_7(tmp_path: Path) -> None:
    convert(MODEL, LDRAW, tmp_path, "fixture")
    hint = (
        f"re-make the checked-in files with `{REMAKE}` (run from the repository root) and bump "
        "CONVERTER_VERSION in brickwork/ldraw3d/write.py if the change of the output is deliberate"
    )
    for suffix in SUFFIXES:
        golden = FIXTURE_DIR / f"fixture{suffix}"
        assert golden.is_file(), f"{golden.name} is missing: {hint}"
        fresh = (tmp_path / f"fixture{suffix}").read_bytes()
        assert fresh == golden.read_bytes(), f"{golden.name} differs from a fresh conversion: {hint}"


def test_failure_in_the_middle_leaves_out_dir_empty_rule_8(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_data: bytes) -> bytes:
        assert any(p.name.endswith(".glb.tmp") for p in tmp_path.iterdir()), "the .glb is written first"
        raise RuntimeError("forced failure")

    monkeypatch.setattr(write_mod, "gzip_bytes", boom)
    with pytest.raises(RuntimeError, match="forced failure"):
        convert(MODEL, LDRAW, tmp_path, "fixture")
    assert os.listdir(tmp_path) == [".fixture.lock"]


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_credit_is_refused_and_writes_nothing(tmp_path: Path, bad: float) -> None:
    # json.dumps would write NaN / Infinity, which is not JSON for a browser or a strict parser
    with pytest.raises(ValueError):
        convert(MODEL, LDRAW, tmp_path, "fixture", credit={"score": bad})
    assert os.listdir(tmp_path) == []


def test_cli_refuses_a_non_finite_credit(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli_main([str(MODEL), str(LDRAW), str(tmp_path), "fixture", "--credit-json", '{"score": NaN}'])
    assert code == 1
    assert "ValueError" in capsys.readouterr().err
    assert os.listdir(tmp_path) == []


def test_failure_while_moving_restores_out_dir_rule_8(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        if Path(dst).name == "fixture.glb.gz":
            raise OSError("forced failure")
        return real_replace(src, dst, *args, **kwargs)

    empty = tmp_path / "empty"
    empty.mkdir()
    old = tmp_path / "old"
    old.mkdir()
    (old / "fixture.glb").write_bytes(b"old glb")
    monkeypatch.setattr(write_mod.os, "replace", failing_replace)
    for out in (empty, old):
        with pytest.raises(OSError, match="forced failure"):
            convert(MODEL, LDRAW, out, "fixture")
    assert os.listdir(empty) == [".fixture.lock"]
    assert sorted(os.listdir(old)) == [".fixture.lock", "fixture.glb"]
    assert (old / "fixture.glb").read_bytes() == b"old glb"


def test_materials_rule_9(converted: SimpleNamespace) -> None:
    js = converted.js
    mats = js["materials"]
    faces = {m["extras"]["code"]: m for m in mats if not m["name"].endswith(" - Edge")}
    glass = faces["43"]
    assert glass["alphaMode"] == "BLEND"
    assert glass["pbrMetallicRoughness"]["baseColorFactor"][3] == pytest.approx(128 / 255)
    chrome = faces["383"]["pbrMetallicRoughness"]
    assert chrome["metallicFactor"] == 1
    assert chrome["roughnessFactor"] == 0
    for node in _batch_nodes(js):
        for prim in js["meshes"][node["mesh"]]["primitives"]:
            assert not mats[prim["material"]]["name"].endswith(" - Edge")
    edge_nodes = _edge_nodes(js)
    assert edge_nodes
    for node in edge_nodes:
        (prim,) = js["meshes"][node["mesh"]]["primitives"]
        assert mats[prim["material"]]["name"].endswith(" - Edge")


def test_table_credit_and_hash_rule_10(converted: SimpleNamespace, slice4: SimpleNamespace) -> None:
    model = slice4.model
    for table in (converted.bw, converted.side):
        assert table["parts"] == ["bwt-box.dat", "bwt-wedge.dat", "bwt-combo.dat"] == model.parts
        assert table["subs"] == ["main", "main > tower.ldr"] == model.subs
        assert table["places"] == [0, 1] == model.places
        assert table["maxStep"] == 3
        assert [row[2] for row in table["inst"]] == [0, 0, 0, 1, 2, 2, 3, 3]
        assert [row[:5] for row in table["inst"]] == [
            [0, 4, 0, 0, 0],
            [0, 4, 0, 0, 0],
            [0, 2, 0, 1, 1],
            [0, 2, 1, 1, 1],
            [1, 1, 2, 0, 0],
            [1, 1, 2, 0, 0],
            [0, 4, 3, 0, 0],
            [2, 1, 3, 0, 0],
        ]
        assert [row[:5] for row in table["inst"]] == [list(row[:5]) for row in model.inst]
        assert table["credit"] == {**CREDIT, "library_release": RELEASE}
        assert table["source_sha256"] == hashlib.sha256(MODEL.read_bytes()).hexdigest()
    copyright_text = converted.js["asset"]["copyright"]
    for value in (*CREDIT.values(), RELEASE):
        assert value in copyright_text


def test_sidecar_rows_carry_the_instance_height(converted: SimpleNamespace, slice4: SimpleNamespace) -> None:
    model = slice4.model
    for table in (converted.bw, converted.side):
        assert all(len(row) == 6 for row in table["inst"])
        assert all(isinstance(row[5], int) and not isinstance(row[5], bool) for row in table["inst"])
        # upward LDraw units (the root transform scales by 0.05 and flips Y): literal, not the code's formula
        assert [row[5] for row in table["inst"]] == [0, 30, 0, 30, 0, 0, 60, 60]


def _chained(error: Exception, cause: Exception) -> Exception:
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OSError(errno.ENOSPC, "No space left on device"), 75),
        (PermissionError("Permission denied"), 75),
        (MemoryError("out of memory"), 75),
        (FileNotFoundError("missing.mpd"), 1),
        (ValueError("bad model"), 1),
        (RecursionError("too deep"), 1),
        (_chained(ValueError("bad"), OSError(errno.ENOSPC, "No space left on device")), 1),
        (_chained(OSError(errno.ENOSPC, "No space left on device"), ValueError("bad")), 75),
    ],
)
def test_cli_exit_code_for_passing_and_definite_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: Exception, expected: int
) -> None:
    def boom(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(main_mod, "convert", boom)
    assert cli_main([str(MODEL), str(LDRAW), str(tmp_path), "fixture"]) == expected
    captured = capsys.readouterr()
    assert captured.out == "" and type(error).__name__ in captured.err


def test_cli_prints_stats_and_exits_1_on_failure(tmp_path: Path, capsys: pytest.CaptureFixture[str], converted: SimpleNamespace) -> None:
    out = tmp_path / "out"
    out.mkdir()
    args = [str(MODEL), str(LDRAW), str(out), "fixture", "--library-release", RELEASE, "--credit-json", json.dumps(CREDIT)]
    assert cli_main(args) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed == dataclasses.asdict(converted.stats)
    for suffix in SUFFIXES:
        assert (out / f"fixture{suffix}").read_bytes() == (converted.out / f"fixture{suffix}").read_bytes()
    failed = tmp_path / "failed"
    failed.mkdir()
    assert cli_main([str(tmp_path / "missing.mpd"), str(LDRAW), str(failed), "fixture"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "missing.mpd" in captured.err
    assert os.listdir(failed) == []


def test_fixture_loose_quad_baked_at_step_0(converted: SimpleNamespace) -> None:
    loose_nodes = _loose_nodes(converted.js)
    assert len(loose_nodes) == 1
    node = loose_nodes[0]
    assert node["name"] == "loose-0"
    assert "extensions" not in node
    assert converted.bw["loose"] == [{"colour": 16, "stepEnd": [0, 0, 0, 6]}]
    assert converted.side["loose"] == converted.bw["loose"]
    prim = converted.js["meshes"][node["mesh"]]["primitives"][0]
    assert prim["mode"] == 4
    assert converted.js["materials"][prim["material"]]["extras"]["code"] == "16"
    idx = converted.glb.acc(prim["indices"]).astype(np.int64)
    assert len(idx) == 6
    scale = node["scale"][0]
    pos = converted.glb.acc(prim["attributes"]["POSITION"])
    want_verts = np.array([[-0.25, 4.5, 0.25], [0.25, 4.5, 0.25], [0.25, 4.5, -0.25], [-0.25, 4.5, -0.25]])
    want_world = want_verts[[0, 1, 2, 0, 2, 3]]
    want_local = (want_world - np.array(node["translation"])) / scale
    matched = _match_triangles(idx, pos, want_local)
    assert np.abs(pos[matched] * scale + np.array(node["translation"]) - want_world).max() <= POS_TOL * scale + 1e-5
    nor = converted.glb.acc(prim["attributes"]["NORMAL"]).astype(np.float64)[matched]
    nor /= np.linalg.norm(nor, axis=1)[:, None]
    assert np.einsum("ij,ij->i", nor, np.tile([0.0, 1.0, 0.0], (6, 1))).min() >= 0.999


def test_loose_quad_in_submodel_placed_twice(tmp_path: Path) -> None:
    mpd_text = MODEL.read_text(encoding="utf-8")
    mpd_text = mpd_text.replace(
        "1 16 0 -90 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat",
        "1 2 -60 -60 0 1 0 0 0 1 0 0 0 1 tower.ldr",
    )
    mpd_text = mpd_text.rstrip("\n") + "\n1 16 0 -60 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat\n"
    mpd = tmp_path / "sub.mpd"
    mpd.write_text(mpd_text, encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    convert(mpd, LDRAW, out, "sub", library_release=RELEASE, credit=CREDIT)
    res = _read(out, "sub")
    loose_nodes = _loose_nodes(res.js)
    assert len(loose_nodes) == 1
    assert res.bw["loose"] == [{"colour": 2, "stepEnd": [0, 6, 6, 6, 12]}]
    assert res.bw["loose"][0]["stepEnd"][0] == 0 and res.bw["loose"][0]["stepEnd"][4] == 12
    prim = res.js["meshes"][loose_nodes[0]["mesh"]]["primitives"][0]
    assert res.js["materials"][prim["material"]]["extras"]["code"] == "2"
    assert len(res.glb.acc(prim["indices"])) == 12


def test_model_without_loose_primitives_has_empty_loose(tmp_path: Path, converted: SimpleNamespace) -> None:
    lines = [ln for ln in MODEL.read_text(encoding="utf-8").splitlines() if "bwt-quad.dat" not in ln]
    mpd = tmp_path / "noloose.mpd"
    mpd.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    convert(mpd, LDRAW, out, "noloose", library_release=RELEASE, credit=CREDIT)
    res = _read(out, "noloose")
    assert res.bw["loose"] == []
    assert res.side["loose"] == []
    assert _loose_nodes(res.js) == []
    for key in ("parts", "subs", "places", "inst"):
        assert res.bw[key] == converted.bw[key]


def test_loose_triangles_are_counted_in_the_stats(tmp_path: Path, converted: SimpleNamespace) -> None:
    lines = [ln for ln in MODEL.read_text(encoding="utf-8").splitlines() if "bwt-quad.dat" not in ln]
    mpd = tmp_path / "noloose.mpd"
    mpd.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    without = convert(mpd, LDRAW, out, "noloose", library_release=RELEASE, credit=CREDIT)
    assert converted.stats.triangles == without.triangles + 2


def test_loose_references_count_against_the_node_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from brickwork.ldraw3d import load as loading
    quad = "1 16 0 -90 0 1 0 0 0 1 0 0 0 1 bwt-quad.dat"
    mpd = tmp_path / "many.mpd"
    mpd.write_text(MODEL.read_text(encoding="utf-8").replace(quad, "\n".join([quad] * 200)), encoding="utf-8")
    monkeypatch.setattr(loading, "MAX_NODES", 100)
    with pytest.raises(ValueError, match="MAX_NODES"):
        loading.load(mpd, LDRAW)


def test_an_interrupted_commit_is_recovered_by_the_next_convert(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lines = [ln for ln in MODEL.read_text(encoding="utf-8").splitlines() if "bwt-quad.dat" not in ln]
    other = tmp_path / "other.mpd"
    other.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    convert(other, LDRAW, out, "fixture")
    real_replace = os.replace
    calls = [0]
    failing = [True]

    def failing_replace(src, dst, *args, **kwargs):
        if failing[0]:
            calls[0] += 1
            if calls[0] > 2:
                raise OSError("killed")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(write_mod.os, "replace", failing_replace)
    with pytest.raises(OSError, match="killed"):
        convert(MODEL, LDRAW, out, "fixture")
    assert any(name.endswith(".tmp") for name in os.listdir(out))
    failing[0] = False
    convert(MODEL, LDRAW, out, "fixture")
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    convert(MODEL, LDRAW, fresh, "fixture")
    assert sorted(os.listdir(out)) == [".fixture.lock", "fixture.bw.json", "fixture.glb", "fixture.glb.gz"]
    for suffix in SUFFIXES:
        assert (out / f"fixture{suffix}").read_bytes() == (fresh / f"fixture{suffix}").read_bytes()


def test_the_source_hash_is_of_the_bytes_that_were_parsed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = MODEL.read_bytes()
    target_line = "1 1 60 -60 0 1 0 0 0 1 0 0 0 1 bwt-combo.dat"
    lines = [ln for ln in first.decode("utf-8").splitlines() if ln != target_line]
    second = ("\n".join(lines) + "\n").encode("utf-8")
    assert second != first
    mpd = tmp_path / "model.mpd"
    mpd.write_bytes(first)
    real = Path.read_bytes

    def fake(self: Path) -> bytes:
        data = real(self)
        if self == mpd:
            mpd.write_bytes(second)
        return data

    monkeypatch.setattr(Path, "read_bytes", fake)
    out = tmp_path / "out"
    out.mkdir()
    convert(mpd, LDRAW, out, "model")
    res = _read(out, "model")
    assert res.bw["source_sha256"] == hashlib.sha256(first).hexdigest()
    assert len(res.bw["inst"]) == 8


_STUD_DAT = "\n".join(
    [
        "0 !LDRAW_ORG Primitive",
        "0 BFC CERTIFY CCW",
        "4 16 -5 0 -5 5 0 -5 5 0 5 -5 0 5",
        "2 24 -5 0 -5 5 0 -5",
        "2 24 5 0 -5 5 0 5",
        "2 24 5 0 5 -5 0 5",
        "2 24 -5 0 5 -5 0 -5",
        "",
    ]
)


def _stud_library(tmp_path: Path) -> Path:
    lib = tmp_path / "ldraw"
    shutil.copytree(LDRAW, lib)
    (lib / "p" / "bwt-stud.dat").write_text(_STUD_DAT, encoding="utf-8")
    return lib


def test_a_model_of_loose_primitives_only_converts_with_steps_and_edges(tmp_path: Path) -> None:
    lib = _stud_library(tmp_path)
    model = tmp_path / "studs.ldr"
    model.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-stud.dat",
                "0 STEP",
                "1 1 0 -20 0 1 0 0 0 1 0 0 0 1 bwt-stud.dat",
                "",
            ]
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    out.mkdir()
    convert(model, lib, out, "studs", library_release=RELEASE, credit=CREDIT)
    res = _read(out, "studs")
    assert res.bw["maxStep"] == 1
    assert len(res.bw["loose"]) == 2
    by_col = {e["colour"]: e for e in res.bw["loose"]}
    assert set(by_col) == {4, 1}
    assert by_col[4]["stepEnd"][0] > 0
    assert by_col[4]["stepEnd"][1] == by_col[4]["stepEnd"][0]
    assert by_col[1]["stepEnd"][0] == 0
    assert by_col[1]["stepEnd"][1] > 0
    assert len(_loose_nodes(res.js)) == 2
    assert res.bw["lines"]
    assert sum(ln["stepEnd"][-1] for ln in res.bw["lines"]) == 2 * 4 * 2
    assert sum(ln["stepEnd"][0] for ln in res.bw["lines"]) == 4 * 2
    assert all(ln["dups"] == 0 for ln in res.bw["lines"])


def test_loose_edges_shared_with_a_part_keep_the_earliest_step(tmp_path: Path) -> None:
    lib = _stud_library(tmp_path)
    model = tmp_path / "stud_then_box.ldr"
    model.write_text(
        "\n".join(
            [
                "1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-stud.dat",
                "0 STEP",
                "1 4 0 -40 0 1 0 0 0 1 0 0 0 1 bwt-box.dat",
                "",
            ]
        ),
        encoding="utf-8",
    )
    out = tmp_path / "out"
    out.mkdir()
    convert(model, lib, out, "stud_then_box", library_release=RELEASE, credit=CREDIT)
    res = _read(out, "stud_then_box")
    assert res.bw["maxStep"] == 1
    for ln in res.bw["lines"]:
        ends = ln["stepEnd"]
        assert all(x <= y for x, y in zip(ends, ends[1:]))
    assert sum(ln["stepEnd"][0] for ln in res.bw["lines"]) == 4 * 2
    assert sum(ln["stepEnd"][-1] for ln in res.bw["lines"]) > 4 * 2


def test_stale_typed_backup_survives_a_failed_next_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lines = [ln for ln in MODEL.read_text(encoding="utf-8").splitlines() if "bwt-quad.dat" not in ln]
    other = tmp_path / "other.mpd"
    other.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    convert(other, LDRAW, out, "fixture")
    recorded = {suffix: (out / f"fixture{suffix}").read_bytes() for suffix in SUFFIXES}
    (out / "fixture.glb").rename(out / ".fixture.abcd1234.glb.bak.tmp")
    real_replace = os.replace

    def failing_replace(src, dst, *args, **kwargs):
        if Path(dst).name == "fixture.glb.gz" and not Path(src).name.endswith(".bak.tmp"):
            raise OSError("forced failure")
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(write_mod.os, "replace", failing_replace)
    with pytest.raises(OSError, match="forced failure"):
        convert(MODEL, LDRAW, out, "fixture")
    assert sorted(os.listdir(out)) == [".fixture.lock", "fixture.bw.json", "fixture.glb", "fixture.glb.gz"]
    for suffix, data in recorded.items():
        assert (out / f"fixture{suffix}").read_bytes() == data
    monkeypatch.setattr(write_mod.os, "replace", real_replace)
    convert(MODEL, LDRAW, out, "fixture")
    assert not any(name.endswith(".tmp") for name in os.listdir(out))


def test_concurrent_converts_are_serialised_by_the_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lines = [ln for ln in MODEL.read_text(encoding="utf-8").splitlines() if "bwt-quad.dat" not in ln]
    other = tmp_path / "other.mpd"
    other.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    expected: dict[str, bytes] = {}
    for i, src in enumerate((MODEL, other)):
        ref = tmp_path / f"ref_{i}"
        ref.mkdir()
        convert(src, LDRAW, ref, "fixture")
        expected[hashlib.sha256(src.read_bytes()).hexdigest()] = (ref / "fixture.glb").read_bytes()

    real_load = write_mod.load
    real_commit = write_mod._commit
    first_in_commit = threading.Event()
    release_first = threading.Event()
    second_loaded = threading.Event()
    second_in_commit = threading.Event()
    guard = threading.Lock()
    commits = 0

    def tracked_load(model_path, *args, **kwargs):
        model = real_load(model_path, *args, **kwargs)
        if Path(model_path) == other:
            second_loaded.set()
        return model

    def tracked_commit(*args, **kwargs):
        nonlocal commits
        with guard:
            commits += 1
            first = commits == 1
        if first:
            first_in_commit.set()
            assert release_first.wait(timeout=30.0)
        else:
            second_in_commit.set()
        return real_commit(*args, **kwargs)

    monkeypatch.setattr(write_mod, "load", tracked_load)
    monkeypatch.setattr(write_mod, "_commit", tracked_commit)
    errors: list[BaseException] = []

    def run(src: Path) -> None:
        try:
            convert(src, LDRAW, out, "fixture")
        except BaseException as exc:
            errors.append(exc)

    t1 = threading.Thread(target=run, args=(MODEL,))
    t2 = threading.Thread(target=run, args=(other,))
    t1.start()
    try:
        assert first_in_commit.wait(timeout=30.0)
        t2.start()
        assert second_loaded.wait(timeout=30.0)
        fd = os.open(out / ".fixture.lock", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            with pytest.raises(BlockingIOError):
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        finally:
            os.close(fd)
        assert not second_in_commit.wait(0.5)
    finally:
        release_first.set()
        t1.join(timeout=30.0)
        if t2.ident is not None:
            t2.join(timeout=30.0)
    assert not t1.is_alive() and not t2.is_alive()
    if errors:
        raise errors[0]
    assert second_in_commit.is_set()
    assert not any(name.endswith(".tmp") for name in os.listdir(out))
    assert sorted(os.listdir(out)) == [".fixture.lock", "fixture.bw.json", "fixture.glb", "fixture.glb.gz"]
    res = _read(out, "fixture")
    assert gzip.decompress(res.gz_bytes) == res.glb_bytes
    sha = res.side["source_sha256"]
    assert sha in expected
    assert res.glb_bytes == expected[sha]


def test_invertnext_part_flips_normals_and_winding(tmp_path: Path) -> None:
    plain_ldr = tmp_path / "plain.ldr"
    inv_ldr = tmp_path / "inv.ldr"
    plain_ldr.write_text("1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n", encoding="utf-8")
    inv_ldr.write_text("0 BFC INVERTNEXT\n1 4 0 0 0 1 0 0 0 1 0 0 0 1 bwt-box.dat\n", encoding="utf-8")
    plain_out = tmp_path / "plain"
    inv_out = tmp_path / "inv"
    plain_out.mkdir()
    inv_out.mkdir()
    convert(plain_ldr, LDRAW, plain_out, "plain")
    convert(inv_ldr, LDRAW, inv_out, "inv")
    plain = _read(plain_out, "plain")
    inv = _read(inv_out, "inv")
    assert plain.side["parts"] == inv.side["parts"] == ["bwt-box.dat"]
    assert len(plain.side["batches"]) == len(inv.side["batches"]) == 1
    pb, ib = plain.side["batches"][0], inv.side["batches"][0]
    assert (ib["part"], ib["colour"]) == (pb["part"], pb["colour"]) == (0, 4)
    (p_node,) = _batch_nodes(plain.js)
    (i_node,) = _batch_nodes(inv.js)
    p_prims = plain.js["meshes"][p_node["mesh"]]["primitives"]
    i_prims = inv.js["meshes"][i_node["mesh"]]["primitives"]
    assert len(p_prims) == len(i_prims) >= 1
    for pp, ip in zip(p_prims, i_prims):
        assert plain.js["materials"][pp["material"]]["extras"]["code"] == inv.js["materials"][ip["material"]]["extras"]["code"]
        p_idx = plain.glb.acc(pp["indices"]).astype(np.int64)
        p_pos = plain.glb.acc(pp["attributes"]["POSITION"]).astype(np.float64)
        p_nor = plain.glb.acc(pp["attributes"]["NORMAL"]).astype(np.float64)
        p_nor /= np.linalg.norm(p_nor, axis=1, keepdims=True)
        i_idx = inv.glb.acc(ip["indices"]).astype(np.int64)
        i_pos = inv.glb.acc(ip["attributes"]["POSITION"]).astype(np.float64)
        i_nor = inv.glb.acc(ip["attributes"]["NORMAL"]).astype(np.float64)
        i_nor /= np.linalg.norm(i_nor, axis=1, keepdims=True)
        p_verts = p_pos[np.lexsort(p_pos.T[::-1])]
        i_verts = i_pos[np.lexsort(i_pos.T[::-1])]
        assert p_verts.shape == i_verts.shape
        assert np.abs(p_verts - i_verts).max() <= POS_TOL
        for label, pos, nor, idx in (("plain", p_pos, p_nor, p_idx), ("inverted", i_pos, i_nor, i_idx)):
            tri = idx.reshape(-1, 3)
            geo = np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])
            lengths = np.linalg.norm(geo, axis=1, keepdims=True)
            assert (lengths > 0).all(), label
            geo /= lengths
            for corner in range(3):
                assert np.einsum("ij,ij->i", geo, nor[tri[:, corner]]).min() >= 0.0, label
        p_tri = p_idx.reshape(-1, 3)
        i_tri = i_idx.reshape(-1, 3)
        assert p_tri.shape == i_tri.shape
        i_rev = i_tri[:, [0, 2, 1]]
        used = np.zeros(len(i_rev), dtype=bool)
        for k in range(len(p_tri)):
            want_p = p_pos[p_tri[k]]
            want_n = -p_nor[p_tri[k]]
            found = False
            for j in range(len(i_rev)):
                if used[j]:
                    continue
                for r in range(3):
                    cand = np.roll(i_rev[j], -r)
                    if np.abs(i_pos[cand] - want_p).max() <= POS_TOL and np.einsum("ij,ij->i", i_nor[cand], want_n).min() >= 0.99:
                        used[j] = True
                        found = True
                        break
                if found:
                    break
            assert found, f"no reversed match for triangle {k}"
        assert used.all()
