# 0062. Read barcodes and Data Matrix codes with zxing-wasm

- **Status:** accepted
- **Date:** 2026-12-28
- **Decided by:** brick-work session, in [#2004](https://github.com/Ulef1005/brick-work/issues/2004)

## Context

Brick Work is to read a set's barcode (EAN-13, UPC-A) and later the Data Matrix code on newer minifigure boxes (#1968) from a picture. The browser's own `BarcodeDetector` is missing in Safari and Firefox and depends on the platform elsewhere. The app has no bundler and loads nothing from other hosts.

## Options considered

1. **`BarcodeDetector` where present, with a fallback.** Uses the browser where it can, but there are two behaviours to test. Rejected.
2. **A pure JavaScript reader.** Needs no WebAssembly. Rejected.
3. **zxing-wasm.** zxing-cpp compiled to WebAssembly, with an ES module that needs no build step. Chosen.

## Decision

Vendor zxing-wasm 3.1.9 under `static/brickwork/vendor/zxing-wasm-3.1.9/`: the reader build only, unmodified, with the licence files. The writer and full builds are left out. The same reader runs in every browser, also for #1968.

The files come from the npm tarball `zxing-wasm-3.1.9.tgz`, checked against the registry's sha512, with no install script run. The binary is built from zxing-cpp commit `16f1d281f280700abb73ea14b16f6af197a98a09`.

`static/web/toni/bw-barcode.js` overrides `locateFile` before the first read, because the library would otherwise fetch the `.wasm` file from a CDN. The library is loaded only at the first read. Its files are not in the service worker's precache list (`ASSETS` in `static/web/toni/sw.js`), so the first read needs a connection to the app.

## Consequences

- The repository and the Docker image grow: `dist/es/reader/index.js` is 44,894 bytes, `dist/es/share.js` 18,388 bytes, the `.wasm` file 958,792 bytes, and the folder with its licences 1,047,365 bytes.
- A page pays for the library only when it reads.
- An update means a new folder, new hashes in `tests/test_barcode_vendor.py`, and a new check of the licences of the C++ libraries.
- A content security policy, if the app ever gets one, must allow WebAssembly (`wasm-unsafe-eval`).
- A Blob may be JPEG, PNG or BMP; other pictures go through a canvas.
- UPC-A is EAN-13 with a leading 0: the library returns 13 digits, with format `EAN13` whenever `EAN13` is requested (in any order), and `UPCA` only when `UPCA` is requested alone.
- Attribution and licence details are recorded in `THIRD_PARTY_NOTICES.md`.

## Links

- [0050-three-js-importmap.md](0050-three-js-importmap.md)
