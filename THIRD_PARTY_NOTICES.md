# Third-party notices

Brick Work is MIT-licensed ([LICENSE](LICENSE)). It was inspired by and started from [BrickTracker](https://gitea.baerentsen.space/FrederikBaerentsen/BrickTracker) by Frederik Baerentsen and contributors, also MIT; its copyright and permission notice is kept in `LICENSE`.

## Bundled assets

| Asset | Where | Licence |
|---|---|---|
| IBM Plex Sans, Sans Condensed and Mono 1.1.0, © 2017 IBM Corp., Reserved Font Name "Plex" (unmodified, from @ibm/plex-*) | `design/fonts/` (served from `static/brickwork/fonts/`, copied to `docs/assets/fonts/`) | SIL Open Font License 1.1, `OFL-IBMPlex.txt` |
| Inter 5.3.0 (latin subset, from @fontsource), for printed labels and the website | `static/web/toni/fonts/` | SIL Open Font License 1.1, `LICENSE-Inter.txt` |
| Geist Mono 5.3.0 (latin subset, from @fontsource), for printed labels and the website | `static/web/toni/fonts/` | SIL Open Font License 1.1, `LICENSE-GeistMono.txt` |
| Patrick Hand, © 2010-2012 Patrick Wagesreiter, for the website | `static/fonts/` | SIL Open Font License 1.1, `OFL-PatrickHand.txt` |
| UI icons (24 px stroke icons) | `static/web/toni/icons/`, `design/components/icons/` (served from `static/brickwork/icons-ui/`) | Drawn for this project; MIT, as the project |
| App icons and Brick Work mark | `design/app-icon/icons/`, `design/logo/` (served from `static/brickwork/`) | Drawn for this project; MIT, as the project |
| Demo illustrations (sets, figures, parts of the invented demo collection) | `design/demo-art/` (drawn by `scripts/demo_art.py`) | Original artwork made for the demo; MIT, as the project. Nothing in them comes from, or is traced from, BrickLink, Rebrickable, Brickset or LEGO pictures |
| three.js 0.181.2 (`build/three.module.min.js`, `build/three.core.min.js`, `examples/jsm/loaders/GLTFLoader.js`, `examples/jsm/utils/BufferGeometryUtils.js`, `examples/jsm/controls/OrbitControls.js`, `examples/jsm/environments/RoomEnvironment.js`, and the other files they import), unmodified; © three.js authors (also includes `examples/jsm/libs/meshopt_decoder.module.js`, © 2016-2024 Arseny Kapoulkine, MIT) | `static/brickwork/vendor/three-0.181.2/` (served from there) | MIT, `static/brickwork/vendor/three-0.181.2/LICENSE` (meshopt_decoder: MIT per its file header) |
| zxing-wasm 3.1.9 (`dist/es/reader/index.js`, `dist/es/share.js`, `dist/reader/zxing_reader.wasm`, unmodified; 1,047,365 bytes with its licences, including 18,388 bytes for `dist/es/share.js`), © 2023 Ze-Zheng Wu (MIT; its C++ part Apache-2.0); the `.wasm` contains zxing-cpp (© its authors, Nu-book Inc. and Axel Waggershauser among them, Apache-2.0), libzueci (© 2022 gitlost, BSD-3-Clause) and stb_image (Sean Barrett, MIT or public domain, used as public domain) | `static/brickwork/vendor/zxing-wasm-3.1.9/` (served from there) | MIT, `static/brickwork/vendor/zxing-wasm-3.1.9/LICENSE`; Apache-2.0, `static/brickwork/vendor/zxing-wasm-3.1.9/LICENSE-ZXingWasm-cpp` and `static/brickwork/vendor/zxing-wasm-3.1.9/LICENSE-zxing-cpp`; BSD-3-Clause, `static/brickwork/vendor/zxing-wasm-3.1.9/LICENSE-libzueci` |
| axe-core 4.14.1 (`axe.min.js`, unmodified), © Deque Systems, Inc. | `not-mit/axe-core-4.14.1/` (development tool for the accessibility measurement; not in the app or the Docker image) | MPL-2.0, `not-mit/axe-core-4.14.1/LICENSE` (third-party parts: `LICENSE-3RD-PARTY.txt`) |
| Logo of Back of the Box Builds | `static/brickwork/backoftheboxbuilds.png` (part of the app and its Docker image) | Used with permission of [Back of the Box Builds](https://www.backoftheboxbuilds.com/), not under MIT; see [`not-mit/NOTICE.md`](not-mit/NOTICE.md) |

## Python dependencies

Installed from PyPI at build time, not bundled: see `requirements.txt` and `requirements-dev.txt`. Checked 2026-10-17 from the installed package metadata: MIT, BSD-2/3-Clause, Apache-2.0, MPL-2.0 (certifi), PSF-2.0, MIT-CMU (pillow) and ZPL-2.1 (zope.event, zope.interface). All are permissive or weak-copyleft open-source licences that fit MIT; none is source-available only.

## Catalogue data and images

Brick Work bundles no catalogue data or images from BrickLink or Brickset, and no pictures from any of them. The repository does hold one folder, [`not-mit/`](not-mit/NOTICE.md), which is **not** under the MIT licence. It holds Rebrickable and LEGO material (the pictures and part lists of the eight real sets that the public demo shows) and two 3D models of the LDraw Official Model Repository, 6085-1 by Stefan Frenz and 21028-1 by Damien Roux, under [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/), with renders we made from LDraw files, and also the development tool axe-core (MPL-2.0, see the table above); the credits and sources are in its notice. It is kept out of the app and the Docker image. The mapping files in `brickwork/catalogue/mappings/` are derived from data of [Rebrickable](https://rebrickable.com) (its downloadable dump and the external ids of its API); Rebrickable allows free use with acknowledgement, which this entry gives. They map Rebrickable's colours, parts and themes to BrickLink and LEGO identifiers and carry no BrickLink catalogue data. Rebrickable's LDraw part and colour mapping files are not bundled in the app or the Docker image: each install downloads them itself. The one exception is a small extract of that mapping, only the rows the two demo models need, in `not-mit/rebrickable/` for the public demo (see its notice). Each install loads its own BrickLink and Rebrickable catalogue files and uses its own API keys; pictures are fetched by the install and stored locally.

## Trademarks

LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this project. Rebrickable and Brickset are trademarks of their owners.

The term 'BrickLink' is a trademark of the LEGO Group BrickLink. This application uses the BrickLink API but is not endorsed or certified by LEGO BrickLink, Inc. (BrickLink API terms; the same notice is in the app under Tools & Admin → About.)

- Segno 1.6.6: BSD-3-Clause, QR matrix generation. Installed from PyPI at image build time. https://github.com/heuer/segno
- Beautiful Soup 4.15.0 (beautifulsoup4) and Soup Sieve 4.1: MIT, HTML parsing for the Official instructions source. Installed from PyPI at image build time. https://www.crummy.com/software/BeautifulSoup/ and https://github.com/facelessuser/soupsieve

- pypdfium2 5.15.2: BSD-3-Clause or Apache-2.0. PDFium: BSD-3-Clause, with bundled dependency licences included in the installed distribution. Used for instruction previews. https://github.com/pypdfium2-team/pypdfium2
- numpy 2.5.5: BSD-3-Clause (plus the licences of its bundled libraries, included in the installed distribution). Installed from PyPI at image build time. https://numpy.org/
- meshoptimizer 0.2.30a0: MIT. Its C++ library is built from the sdist in the image's builder stage; the wheel is installed in the final stage. https://github.com/zeux/meshoptimizer
