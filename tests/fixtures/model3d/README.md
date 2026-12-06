# 3D LDraw Fixture Model

Synthetic LDraw fixture model and part library for 3D model tests. None of these files comes from the LDraw library; all files were written from scratch for this test.

## Files

- `fixture.mpd`: Multi-part model with main model `fixture.ldr`, embedded sub-model `tower.ldr`, three step groups, a mirrored `bwt-wedge.dat`, and a direct `bwt-quad.dat` primitive reference (a bare name, as real models reference loose studs).
- `inventory.json`: Made-up set list for later slices: set `bwt-1` using LDraw part names and colour codes (includes an unplaced `bwt-lamp.dat` line and omits `bwt-combo.dat`).
- `ldraw/LDConfig.ldr`: Minimal colour table with made-up names and values defining codes 1, 2, 4, 24, 43 (`ALPHA 128`), and 383 (`CHROME`).
- `ldraw/parts/bwt-box.dat`: Closed 20 LDU cube centered on the origin with 6 outward CCW quads and 12 edges.
- `ldraw/parts/bwt-wedge.dat`: Asymmetric closed wedge with outward CCW winding, one `CHROME` face (colour 383), and no mirror symmetry.
- `ldraw/parts/bwt-combo.dat`: Composite part referencing `bwt-box.dat` and rotated subpart `s\bwt-combo-s01.dat`.
- `ldraw/parts/s/bwt-combo-s01.dat`: Subpart containing a single 10x10 LDU translucent quad (colour 43).
- `ldraw/p/bwt-quad.dat`: Primitive containing a single 10x10 LDU quad (colour 16).
- `fixture.glb`, `fixture.glb.gz`, `fixture.bw.json`: The fixture converted by `brickwork/ldraw3d` (#1168 slice 5), made from the repository root with `python -m brickwork.ldraw3d tests/fixtures/model3d/fixture.mpd tests/fixtures/model3d/ldraw tests/fixtures/model3d fixture`; `tests/test_ldraw3d_write.py` compares them byte for byte with a fresh conversion, so re-make them and bump `CONVERTER_VERSION` after any deliberate change of the output.
- `README.md`: Documents each fixture file, instance counts, and expected step numbers.

## Expected Steps

Global pre-order step counter (`0 STEP` inside `tower.ldr` advances the counter before group 2, giving four step numbers 0 to 3):

| instance | step |
|---|---|
| box colour 4 (group 1), twice | 0, 0 |
| tower box 1 (colour 2) | 0 |
| tower box 2 (colour 2, after the marker) | 1 |
| wedge colour 1, plain and mirrored | 2, 2 |
| box colour 4 (group 3) | 3 |
| combo colour 1 | 3 |

- `max_step` is 3.
- The direct `bwt-quad` reference is not an instance.
- Total: 8 instances (box 5, wedge 2, combo 1).

## expected_3efb04f7.npz

Results of `brickwork/ldraw3d/mesh.py` at commit 3efb04f7 (#1168 slice 4, before its review rounds), pinned once so `tests/test_ldraw3d_mesh.py` can check that the review fixes left well-formed parts unchanged without reading git history: the normals of a part with three faces on one edge, the fixture's edge segments, and the sub-part path of a part with primitives in colours 16 and 24. The part files are written by those tests.
