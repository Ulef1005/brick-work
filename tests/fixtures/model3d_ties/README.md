# 3D Ties Fixture Model

Synthetic LDraw fixture model, part library, and set inventory for placement-tie tests (`#1100`). All files are synthetic and written from scratch.

## Files

- `model.mpd`: Multi-part model with main model `model.ldr` and figure sub-models `fig-a.ldr` (placed twice) and `fig-b.ldr` (placed once).
- `inventory.json`: Set `bwt-1` lines (`bwt-box.dat` in colours 4 and 2, `bwt-wedge.dat`, `bwt-split-a.dat`, `bwt-split-b.dat`, and unplaced `bwt-lamp.dat`; omits `bwt-combo.dat` and `bwt-acc.dat`) plus `figures` entries for `fig-a.ldr` and `fig-b.ldr`.
- `ldraw/LDConfig.ldr`: Minimal colour table defining codes 1, 2, 4, 16, and 24.
- `ldraw/parts/bwt-box.dat`: Closed 20 LDU cube (same geometry as `tests/fixtures/model3d/ldraw/parts/bwt-box.dat`).
- `ldraw/parts/bwt-wedge.dat`: Asymmetric closed wedge (same geometry as `tests/fixtures/model3d/ldraw/parts/bwt-wedge.dat`).
- `ldraw/parts/bwt-combo.dat`: Part wrapping `bwt-box.dat`; mapped in tests to an item absent from the set's list.
- `ldraw/parts/bwt-split-a.dat`, `ldraw/parts/bwt-split-b.dat`: Parts of a split group, each wrapping `bwt-box.dat`.
- `ldraw/parts/bwt-acc.dat`: Loose accessory wrapping `bwt-box.dat`; left unmapped in tests.
- `ldraw/parts/bwt-fig-torso.dat`, `bwt-fig-arm.dat`, `bwt-fig-hand.dat`, `bwt-fig-hips.dat`, `bwt-fig-leg.dat`, `bwt-fig-head.dat`: Minifigure parts, each wrapping `bwt-box.dat`.
- `model.glb`, `model.glb.gz`, `model.bw.json`: Converted files made by the converter and added by a later step from the repo root with `python -m brickwork.ldraw3d tests/fixtures/model3d_ties/model.mpd tests/fixtures/model3d_ties/ldraw tests/fixtures/model3d_ties model`.
- `README.md`: Documents every file, instance counts, test mapping, and figure colour inheritance.

## Instances and Mapping

- Main model (`14` instances): `bwt-box.dat` colour 4 (`3`), `bwt-box.dat` colour 2 (`2`), `bwt-wedge.dat` colour 1 plain and mirrored (`2`), `bwt-combo.dat` colour 1 (`1`), `bwt-split-a.dat` colour 1 (`3`), `bwt-split-b.dat` colour 1 (`2`), `bwt-acc.dat` colour 1 (`1`).
- Sub-models (`27` instances): `fig-a.ldr` (`2` × `9` pieces) and `fig-b.ldr` (`1` × `9` pieces), giving `41` flattened instances in total.
- Test mapping (`tests.model3d_helpers.add_ties_mapping`): maps codes `1`, `2`, `4` and all `bwt-*` parts above except `bwt-acc` (which stays unmapped) and maps `bwt-combo` to an item not on the set's list.
- Figure colours: pieces in `fig-a.ldr` and `fig-b.ldr` using colour 16 inherit colour 1 from the placed figure, as recorded in `inventory.json`.
