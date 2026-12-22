# 0050. Three.js for the 3D viewer, loaded through an importmap

- **Status:** accepted
- **Date:** 2026-12-07
- **Decided by:** brick-work session, [#1101](https://github.com/Ulef1005/brick-work/issues/1101)

## Context

Brick Work's 3D set viewer needs a WebGL rendering library and GLTF loader to display the instanced GLB models produced from LDraw OMR files (ADR 0047, ADR 0049). The application has no third-party front-end script today, and no JavaScript bundler.

## Options considered

1. **Load three.js from a public CDN** — avoids storing library files in the repository, but breaks self-hosted offline installs and conflicts with the local service worker model. Rejected.
2. **Introduce a front-end bundler build step** — would resolve bare `three` imports at build time, but the repository has no Node/bundler pipeline for the app front end. Rejected.
3. **Copy a single minified bundle file** — keeps one file, but loses `examples/jsm/` addons such as `GLTFLoader`, `BufferGeometryUtils`, `OrbitControls`, and `meshopt_decoder` that import `three` and each other. Rejected.

Recommendation at the time, and why: vendor upstream's files in upstream's layout, because it needs no build step and no network.

## Decision

Vendor `three.js` 0.181.2 unmodified under `static/brickwork/vendor/three-0.181.2/` using upstream's own folder layout (`build/`, `examples/jsm/`, `LICENSE`), because its modules import each other by relative path. Load it via ES modules and a single `<script type="importmap">` mapping `"three"` (served through `bw_static` so it carries `?v=`) and `"three/addons/"` (served as a plain `url_for('static', ...)` URL prefix ending in `/` with no query string).

The importmap is emitted by the Jinja macro `model3d_assets()` and is loaded ONLY by the 3D viewer; no other page loads three.js or the importmap. The vendored directory is excluded from the service worker precache list (`ASSETS` in `static/web/toni/sw.js`).

## Consequences

- `three.js` (with `meshopt_decoder`) is the first third-party script bundled in the application.
- Upgrading three.js means replacing the vendored directory and updating the versioned path in `model3d_assets()` and notices.
- `scripts/brand_assets.py` skips `static/brickwork/vendor/`, which holds third-party files only; `tests/test_model3d_vendor.py` pins what is in it.
- Attribution and licence details are recorded in `THIRD_PARTY_NOTICES.md`.

## Links

- [0047-3d-set-models-omr-python-glb.md](0047-3d-set-models-omr-python-glb.md)
- [0049-set-model-table-and-files.md](0049-set-model-table-and-files.md)

## Amendment of 2026-12-21 (#1655)

The vendored files include `examples/jsm/environments/RoomEnvironment.js`, used to light the model.
