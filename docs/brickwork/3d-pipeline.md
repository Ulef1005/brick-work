---
audience: developer
verified: 1.3
---

# The pipeline for 3D models

How a set gets its 3D model: lookup, download, conversion, and display. The decisions are [ADR 0047](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0047-3d-set-models-omr-python-glb.md) (source and converter) and [ADR 0050](https://github.com/Ulef1005/brick-work/blob/main/docs/adr/0050-three-js-importmap.md) (viewer). The jobs live in the same tables as the [import pipeline](pipeline.md), each with one step.

## Lookup and download: the `omr` step

`core.model_fetch` looks a set up by its set number in the list of the LDraw Official Model Repository (OMR) and downloads its model files. These queue a job: adding a set, **Find and download 3D models**, and **Set up 3D models**. A set that comes in through Sync or an import queues one too. So do `POST /jobs/models` and the download of found models that **Jobs** offers after a check. A set without a model is looked up again 28 days after its last lookup.

- Nothing is queued unless `BW_OMR_FETCH` is `1` (the released image sets it).
- The list is the repository's `omr.csv`. It is read at most once a day and kept in `data/omr/list.json`, so a batch of lookups does not ask the site about each set. No set pages are read.
- A set that is not in the list gets a `none` row in `set_model`. A list that cannot be read, or is much shorter than the last one, is not used: the last good list stays. Without one, the lookup leaves the set unrecorded and tries again later.
- Requests go only to `https://library.ldraw.org`, without following redirects, at least 2 seconds apart.
- A `Retry-After` answer makes the job wait, at most an hour at a time. A network error is tried again, and the job fails after three attempts.
- A model file is stored as `data/models/<id>.mpd` under the media folder, where `<id>` is the `set_model` row. Author and licence are read from its header, the row becomes `pending` and a `convert` job is queued.

The list of fan builds is not part of this pipeline. It is fetched only on request through `core/site_builds.fetch_list`: no drainer pass and no page asks for it. `omr_list.fetch` shares one request between callers at the same time. A `ListSpec` without an age or pauses is a list that is only fetched on request.

## Conversion: the `convert` step

`core.model_convert` converts one model at a time in a child process (`brickwork.core.model_convert_child`, the same options as [`python -m brickwork.ldraw3d`](../reference/cli.md#ldraw3d)).

- Without the parts library the job waits and the model stays `pending`.
- Only one 3D conversion runs at a time. Sets and single parts share this limit. A set's job that meets another conversion waits a few seconds and tries again, and the wait does not count as an attempt.
- In the background, `core.part_prepare` makes the shapes of the 600 most used parts that have a file of their own, skipping prints, stickers, and retired parts. It makes one part at a time with a one-second pause, gives way to jobs and recent user requests, and stops at half of the shape store limit. When the store is full, shapes of old releases and converter versions are removed first, then unused prepared shapes, before any shape a user opened. A background conversion ends after 20 seconds, and that limit is not recorded as a failure. `brickwork worker` prepares nothing, so a run you wait for ends with its queue.
- The child is limited to 3 GiB of address space and 180 seconds of CPU time where the system accepts the limits. macOS does not enforce the memory limit. The child is stopped after 240 seconds.
- It writes `<id>.glb`, `<id>.glb.gz` and `<id>.bw.json` to `data/models/`, and the row becomes `ready`.
- At start, conversions are queued for `pending` rows, for `ready` rows whose GLB is missing, and for rows made with an older converter or library release. A `failed` row with no source file (a 404 on download) is not queued.
- At start, what was cancelled in **Jobs** stays cancelled. A cancelled model lookup is not repeated after 28 days; **Find and download 3D models** asks again. A cancelled conversion waits for **Convert again** or **Set up 3D models**.

## The parts library

The LDraw parts library is kept in `data/catalogue-src/ldraw/<release>/`, about 620 MB unpacked. **Download LDraw parts library** fetches it, and so do **Set up 3D models** and the last step of a catalogue **Re-download**. Each takes the whole `complete.zip` from library.ldraw.org, only when a newer release is out than the one on disk, checks it, and removes the older releases. It is not fetched on a timer.

## The `.bw.json` sidecar

The sidecar holds the same data as `extras.bw` in the GLB, so the server can read it without opening the model. It is compact JSON with sorted keys and no date: the same model, library and converter version give the same bytes.

- `inst[i]` is `[part, colour, step, sub, place]`, one entry per piece. Other data names a piece by its position in this list.
- `subs` lists sub-model paths (`"main"`, `"main > tower.ldr"`), every ancestor before its child.
- `places[p]` is the `subs` index of the `p`-th sub-model placement; `0` is the main model.
- The credit (author, licence, OMR page, converter) and the sha256 of the model file are included.

The full rules are in the amendment of 2026-12-06 in ADR 0047.

## The viewer

The set pages load `/models/<id>.glb` (login required; the `.gz` file is sent to a browser that accepts gzip, and the answer is cached until the model is converted again). The browser draws it with the vendored three.js (`GLTFLoader`, `OrbitControls`, `RoomEnvironment`, `meshopt_decoder`) in `static/web/toni/bw-model3d*.js`. Matching the pieces to the set's part list, the steps and the sections happens on the server and is readable through the [API](api-v2.md).
