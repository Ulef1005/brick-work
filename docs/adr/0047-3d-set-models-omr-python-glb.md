# 0047. 3D set models: LDraw OMR by set number, converted in Python to an instanced GLB

- **Status:** accepted
- **Date:** 2026-12-03, last amended 2026-12-23
- **Decided by:** product session, #1097 C1

## Context

Milestone X shows sets in 3D for every user of the open-source app (#1101 to #1113). The LDraw Official Model Repository (OMR) has models for about 1,500 sets; the LDraw parts library holds the part shapes. The POC #1097 tested access, licences, viewers, formats on a phone, matching against Brick Work's inventories, and a Python converter against the three.js one.

## Decision

- **Source:** a set's models are looked up by set number in the OMR's list of models, `omr.csv`, on Add and from a settings button. The list is read at most once a day and kept in the data folder. Requests go out one at a time, with a user agent naming Brick Work. No set pages are read and there is no crawl. All of a set's models are kept with their flags.
- **Parts library:** the LDraw parts library is a catalogue source in the normal sync: `complete.zip` first, the monthly update zips after, in the data folder, never in the image or the browser.
- **Conversion:** on the server, in Python, once per model and again after a library update, as a background job. The output is an instanced GLB per part and colour, with meshopt and quantization and no conditional lines. It uses numpy, pygltflib and meshoptimizer; the image gets a builder stage for meshoptimizer's C++ build. The converter is a module with no Brick Work imports, so it can be released as its own package.
- **Display:** three.js GLTFLoader in the browser, with an instance table (part, colour, step, sub-model) in the GLB's `extras` for pick, tint and steps. Large models get a triangle budget.
- **Matching:** LDraw numbers map to Brick Work's through Rebrickable's `part_mappings.csv` and `color_mappings.csv` with a small rule layer; minifigures, split parts, prints and stickers, spares and alternate builds are matched separately and never counted as a gap.
- **Licence and credit:** models and parts are CC BY 2.0/4.0 or CC0. Every view names the model's author, licence and OMR page and says the model was converted; LDraw.org is credited in the notices and the viewer.

## Alternatives

- **Conversion in Node (three.js LDrawLoader and gltf-transform):** works, but adds about 160 to 180 MB to the image and a second runtime. In the POC it was 4 to 6 times slower and used twice the memory of the Python converter, and the spike's transform step dropped the transforms of nested part groups.
- **The OMR's own viewer (ldbi):** fast, but it merges by colour: no pick, tint or steps.
- **The raw or packed `.mpd` in the browser:** about 5 s to parse and about 420 MB heap per model; too heavy for a phone.
- **Conversion in the browser:** phones run out of memory on large models.
- **A crawl of the OMR:** a crawl from every install would load a volunteer site. The list `omr.csv` is read once a day instead, and only the model files of sets in the collection are downloaded.

## Consequences

- No new runtime in the image; a C++ builder stage for meshoptimizer, which is an alpha published only as source. The wrapper lacks the octahedral filter encoder (called through ctypes) and has a broken 16-bit index decode; both are pinned and tested.
- The parts library takes about 620 MB unpacked in the data folder of installs that use 3D.
- Conversion on arm64 Linux is not measured yet (M1: 1.5 s for a normal set, 6 to 7 s for the largest); it is the first task of #1168.
- Primitives referenced directly by a sub-model are not drawn yet; #1168 draws them or records why not.
- Large models (about 4.5 M triangles) turn at 28 to 40 fps on a current phone until the triangle budget lands.

## Amendment of 2026-12-06: what the converter writes (#1168)

Decided by the product session with the architect's advice, after the cold tests of the #1168 slices. It replaces the matching wording above where they differ.

- **One mode.** The converter always bakes the matrix of nested sub-model groups into the part's geometry (the spike's `--fix-subgroups`). The spike's default, which loses horse heads and winds mirrored hands wrongly, is not kept; neither is its `--pad-like-b2` mode.
- **Three files per model.** `<name>.glb` (instanced, meshopt, quantization), `<name>.glb.gz` (the same bytes, gzip with a fixed header so the file is repeatable) and `<name>.bw.json`, the sidecar. The instance table in the GLB's `extras.bw` and the sidecar are the same data; the sidecar lets the server and the app read it without opening the GLB. No file carries a date: converting the same model with the same library and the same `CONVERTER_VERSION` gives the same bytes. `CONVERTER_VERSION` is raised on any change of the output.
- **Instance table.** `inst[i]` is `[part, colour, step, sub, place]`. `subs` lists sub-model paths (`"main"`, `"main > tower.ldr"`, ...), every ancestor before its child. `places[p]` is the `subs` index of the `p`-th sub-model placement, numbered in the pre-order walk of the model tree over every sub-model line, with `p = 0` the main model. One sub-model file placed several times has one `subs` entry and several places, which is how a reader tells the minifigures of OMR sets apart. `places` holds no parent: a reader derives a placement's parent from the pre-order numbering and the paths (#1100 slice 3). A file name that contains `" > "` is a load error. The table holds no positions. A copy's state in the model names instances by their position in `inst`. In an alternate model, the pieces of a set line that the model does not use take the copy's gaps first.
- **Steps** are the global pre-order counter of the spike's `compute_steps` (the same count three.js's LDrawLoader makes): a `0 STEP` line inside a sub-model advances the steps of everything after it, the main model's later groups included.
- **Credit** (author, licence, OMR page, converter) and the sha256 of the model file are written into `extras.bw` and the sidecar; the OMR page is derived from the set number.

## Amendment of 2026-12-21: as built (#1655)

- **No pygltflib.** The GLB is written by `brickwork/ldraw3d/write.py`. The converter's dependencies are numpy and meshoptimizer.
- **Parts library.** It is not part of the catalogue sync as such and no monthly update zips are applied. `store4.ldraw_library` downloads `complete.zip` when a newer release is out, from its own button, **Set up 3D models** or the last step of a catalogue re-download.
- **Primitives referenced directly by a sub-model are drawn**, grouped by colour and step. This replaces the consequence above that says they are not.

## Amendment of 2026-12-23: the list instead of page reads (#1811)

2026-12-23 #1811: the LDraw maintainers asked for the list instead of page reads.

- **Lookup.** Brick Work reads `omr.csv` at most once a day, keeps it as `data/omr/list.json` and looks sets up there. It no longer reads or parses a set's page.
- **Unreadable list.** The last good list stays in use. Without one, the lookup waits and tries again, and nothing is recorded about the set. A broken list never reads as "no model".
- **Models that left the list.** A model that was found or downloaded stays. Only one whose file the repository refused goes.
- **Tools & Admin.** One line counts the sets that were looked up and have no model in the repository. The list cannot tell a set without a page from a set whose page has no model.
- **Unchanged.** The viewer still links to the set's OMR page for the credit.
