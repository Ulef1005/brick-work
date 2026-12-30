# Not MIT: Rebrickable, LEGO and LDraw material, axe-core, and outside this folder the logo of Back of the Box Builds and the group pictures

Everything in this folder is **not** under the MIT licence that covers the rest of this repository. Apart from axe-core, it is third-party material that the public demo and the website pictures use: Rebrickable and LEGO material, seven 3D models of the LDraw Official Model Repository (CC BY 2.0; two in `models/` and five more in `site-models/`, with website pictures of all seven), and pictures we rendered from LDraw files. axe-core (MPL-2.0) is a development tool for the accessibility measurement (`scripts/axe_states.py`); the demo and the website never use it. Two things of this notice do not lie in this folder. The logo of Back of the Box Builds lies at `static/brickwork/backoftheboxbuilds.png`, is part of the app and its Docker image, belongs to the site, is used with its permission and is not under the MIT licence. The 12 group pictures of the page 3D parts lie in `static/web/toni/parts3d/`, are part of the app and its Docker image and are drawn from LDraw part files (see their section below).

## Who owns what

| What | Where | Owner |
|---|---|---|
| Set, minifigure and part pictures | `rebrickable/images/` | Pictures of LEGO products: the LEGO Group owns the products and, for the catalogue photos, the pictures. Rebrickable hosts them and supplies the part renders. |
| Set, part, colour and minifigure data (names, numbers, years, part lists) and **element ids** (LEGO's id of one part in one colour, from `elements.csv`) | `rebrickable/sets.json` | [Rebrickable](https://rebrickable.com), from its CSV download. |
| 3D models of 6085-1 and 21028-1, and our renders | `models/` | The model authors and the LDraw part authors, under CC BY 2.0 and CC BY 4.0. The renders are made by Brick Work from those models and parts and carry the same credit and licences (see the section on `models/` below). |
| 3D models of five more sets, and website pictures of all seven | `site-models/` | The model authors and the LDraw part authors, under CC BY 2.0 and CC BY 4.0. The pictures are rendered by Brick Work from those models and parts and carry the same credit and licences (see the section on `site-models/` below). |
| axe-core 4.14.1, unmodified | `axe-core-4.14.1/` | Deque Systems, Inc., under MPL-2.0 (`LICENSE`; third-party parts: `LICENSE-3RD-PARTY.txt`). Source: https://registry.npmjs.org/axe-core/-/axe-core-4.14.1.tgz; SHA-256 of `axe.min.js`: `29348999450cdf2849a8e70b7912fc2da85a849da39c0d0d5394f51d4a9ed95c`. |
| Logo of Back of the Box Builds | `static/brickwork/backoftheboxbuilds.png` (outside this folder; in the app and its Docker image) | [Back of the Box Builds](https://www.backoftheboxbuilds.com/), used with permission, not under MIT (see the section below). |
| 12 group pictures of the page 3D parts | `static/web/toni/parts3d/` (outside this folder; in the app and its Docker image) | The LDraw part authors, under CC BY 4.0, some also CC BY 2.0; drawn by Brick Work (see the section below). |

LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this project. Rebrickable is a trademark of its owner.

## Why it is here, and the terms behind it

Rebrickable's terms ([rebrickable.com/terms](https://rebrickable.com/terms), read on 2026-11-13) say that "Images of Sets, Parts and Minifigs may be used on external websites or apps", that LDraw part renders are offered for bulk download on its Downloads page, and that its set and part pictures "are LEGO IP. You may use them, but their usage must adhere to the LEGO copyright rules." The LEGO Fair Play policy adds that the LEGO logo must not appear on an unofficial site, so every picture here was opened and checked for the logo and for box art.

The terms speak of use on websites and apps and do not clearly cover redistribution in a public repository. The owner of this repository decided on 2026-11-13 to keep the material in this one separate, clearly marked folder anyway.

## What you may and may not do

- You may read and run the demo and the website with these files, as this repository does.
- For `rebrickable/`, you may **not** treat them as MIT-licensed, reuse them in another project under that licence, or include them in a product or a release package.
- For `rebrickable/`, you may **not** use the pictures to train AI models, and you may not download more of them in bulk or by script; Rebrickable's terms forbid both.
- For `models/` and `site-models/`, you may reuse the models and our renders under the Creative Commons licences named in their sections below, with the credit given there. This grants no rights in LEGO's designs.
- If the owner of any of this material asks for it to be removed, it is removed.

## Where it stays out

The folder is not part of the Python package, not copied into the Docker image (`.dockerignore`), and not part of a release. The site build copies the pictures it needs to the public demo and the website only.

## Credit

Part and set images: Rebrickable. Data: Rebrickable.

3D models: Stefan Frenz (6085-1 Black Monarch's Castle), Max Martin Richter (10182-1 Cafe Corner), Philippe Hurbain (6285-1 Black Seas Barracuda), Willy Tschager (924-1 Space Transporter), Takeshi Takahashi (5770-1 Lighthouse Island), Merlijn Wissink (31028-1 Sea Plane) and Damien Roux (21028-1 New York City), LDraw Official Model Repository, CC BY 2.0, converted by Brick Work into display files (`models/` and `site-models/`); parts: LDraw.org Parts Library, CC BY 4.0, some also CC BY 2.0; renders: Brick Work, made from these models and parts.

## How it was made

`rebrickable/sets.json` is cut from Rebrickable's CSV download by `scripts/extract_rebrickable.py`. The element ids (#676) are the only column of `elements.csv` it keeps: one id for each part-and-colour line of the eight sets and their figures (the lowest when Rebrickable lists several), 1,579 of the 1,634 lines (1,459 of 1,480 for the first seven sets, before 6085-1 was added with #1261); no design ids, no element pictures. They are LEGO's own identifiers for a part in a colour, published in Rebrickable's download; this folder's terms above apply to them as to the rest of the data. **Checked on 2026-11-24, and what was not:** the ids come from the 2026-11-11 download, read as a local file; the extraction, the ids-only scope and the 1,459 of 1,480 count of the first seven sets were checked in code and tests. Rebrickable's Downloads and Terms pages answered the tooling with 402 and 403 on that day, so the wording of the licence for `elements.csv` was **not read**. [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) records free use with acknowledgement for the dump, and that is all this entry rests on. **Confirmed on 2026-11-25:** the repository owner confirmed that the terms allow keeping the element ids here. Each set picture was fetched once, by hand, from the picture URL named in that download, checked, and resized. Part pictures come from Rebrickable's LDraw render zips on its Downloads page (the render of the assembly 91968c01, the train buffer with its mount, is the one the zip holds for its base part 91968, which has no render of its own). Six more renders (2540 Black, 3004 Medium Blue, 3008 Dark Brown, 30099 Dark Brown, and 32039 and 42135 in Black, the Change variant tutorial's pair) are byte-for-byte members of the per-colour render zips Ulf downloaded from the Downloads page, each opened and checked on 2026-11-16; none carries a logo or box art, and the moulded stud text is part of the geometry. The picture of the minifigure fig-004770 was fetched once, by hand, like the set pictures. The collection built around these sets in the demo (copies, storage, prices, orders) is invented.

**Scripted fetch, 2026-11-23 (Ulf's decision, asked in the brick-work-marketing session: "Scripted API download anyway").** This goes against the rule above and against Rebrickable's terms section 5.2 ("You may not automate downloading of any images from the site other than that downloads page"); the repo owner chose it knowingly for the demo (#643), and the wiki-agent did not and could not waive it. `scripts/fetch_demo_pictures.py` fetched, once, one picture for each of the 1,099 part and colour pairs of the seven sets (the figures' printed torsos, heads and hats included) and the 23 minifigure pictures the folder did not hold, through the Rebrickable API (key from the environment at run time, one request per second, 1,122 pictures in all). A contact sheet of a sample of the pictures was opened and checked: part renders and minifigure photos, no logo and no box art. The script is not run again; the list of pictures is fixed by the sets in `sets.json`. If Rebrickable asks for removal, remove `images/parts/` and `images/minifigs/` as listed in `manifest.json` and rebuild the demo.

**Smaller files, 2026-11-30 (Ulf: "id images sizes have to be reduced do it").** The 24 pictures over 200 KB (23 minifigures at 800 px, one part) were re-encoded once on a Mac with `sips`. The minifigures went to 640 px, the largest size the demo asks for (`srcset` 640w), and the part kept its 500 px; all are JPEG quality 75. Nothing was downloaded again. Those 24 went from 9.3 MB to 1.5 MB, the largest is now 183 KB.

**Part pictures of 6085-1 (#1261).** The set has 142 part-and-colour pairs, its figures' parts included. 21 were already here. 98 come from the LDraw part renders that Rebrickable offers for bulk download on its Downloads page (downloaded on 2026-11-11, copied from that file on 2026-12-07); nothing was fetched from Rebrickable by script for this set. The 98 pictures were checked on 2026-12-07: part renders, no box art. Of the other 23 pairs, 20 are our own renders, see `models/` below; three have no picture and show the app's missing-picture tile (the two strings 56823c30 and 56823c75 in black, and 970c03 in colour 4).

**LDraw mapping extract (#1261).** `rebrickable/part_mappings.csv` (128 rows) and `rebrickable/color_mappings.csv` (17 rows) are the rows of Rebrickable's LDraw part and colour mapping that the two models need, so the demo's Missing view can tie model parts to the part lists. Source: Rebrickable's API (the external ids of parts and colours), fetched on 2026-10-23. The API gave no import or export flags; both flags are set to `True` in the extract. Rows are cut by `scripts/extract_ldraw_mappings.py`: parts and colours of the eight sets that a model uses, nothing else. The terms page of Rebrickable's API was not read for this extract. The files are read only by the demo build; the app and the Docker image do not carry them.

## The 3D models and our own renders (`models/`)

This folder holds display files converted from two models of the [LDraw Official Model Repository](https://library.ldraw.org/omr), and pictures we rendered from LDraw files.

| Set | Model by | Licence | Source |
|---|---|---|---|
| 6085-1 Black Monarch's Castle | Stefan Frenz | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [6085-1](https://library.ldraw.org/omr/set/6085-1) ([file](https://library.ldraw.org/media/omr_models/1619/6085-1.mpd)) |
| 21028-1 New York City | Damien Roux | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [21028-1](https://library.ldraw.org/omr/set/21028-1) ([file](https://library.ldraw.org/media/omr_models/284/21028-1.mpd)) |

The parts in them come from the [LDraw.org Parts Library](https://www.ldraw.org/) by its part authors, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), some of them also under CC BY 2.0. Changes: the models were converted for Brick Work into display files. The pictures of 6085-1, its 6 figures and 20 of the 23 part-and-colour pairs that the Rebrickable download does not hold were rendered by us from the same model and parts library; they are not photos and not Rebrickable's pictures. Three of the 23 have no picture and show the app's missing-picture tile. The models and these renders may be reused under the licences above, with this credit and the changes named. That grants no rights in the designs of the sets or the prints on the parts, which are the LEGO Group's. LDraw.org and the model and part authors do not endorse Brick Work. The set picture `models/images/sets/6085-1.png` is made by `design/sources/x/set_picture.py` (docstring: inputs, size, edge opacity, crop), which renders the converted model with `model_shots.html` and three.js 0.181.2; to redo it run `python3 design/sources/x/set_picture.py not-mit/models/6085-1.glb not-mit/models/images/sets/6085-1.png <node_modules/three> [chrome]`.

## The website's 3D models (`site-models/`)

This folder holds display files converted from five models of the [LDraw Official Model Repository](https://library.ldraw.org/omr), and tile and still pictures we rendered for the website from all seven models listed in `site-models/models.json`. For 6085-1 and 21028-1, the display file lies in `models/` and only the website's pictures lie here.

| Set | Model by | Licence | Source |
|---|---|---|---|
| 6085-1 Black Monarch's Castle (display file in `models/`, only the website's pictures lie here) | Stefan Frenz | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [6085-1](https://library.ldraw.org/omr/set/6085-1) ([file](https://library.ldraw.org/media/omr_models/1619/6085-1.mpd)) |
| 10182-1 Cafe Corner | Max Martin Richter | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [10182-1](https://library.ldraw.org/omr/set/10182-1) ([file](https://library.ldraw.org/media/omr_models/997/10182-1.mpd)) |
| 6285-1 Black Seas Barracuda | Philippe Hurbain | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [6285-1](https://library.ldraw.org/omr/set/6285-1) ([file](https://library.ldraw.org/media/omr_models/1512/6285-1.mpd)) |
| 924-1 Space Transporter | Willy Tschager | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [924-1](https://library.ldraw.org/omr/set/924-1) ([file](https://library.ldraw.org/media/omr_models/118/924-1.mpd)) |
| 5770-1 Lighthouse Island | Takeshi Takahashi | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [5770-1](https://library.ldraw.org/omr/set/5770-1) ([file](https://library.ldraw.org/media/omr_models/1735/5770-1.mpd)) |
| 31028-1 Sea Plane | Merlijn Wissink | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [31028-1](https://library.ldraw.org/omr/set/31028-1) ([file](https://library.ldraw.org/media/omr_models/287/31028-1.mpd)) |
| 21028-1 New York City (display file in `models/`, only the website's pictures lie here) | Damien Roux | [CC BY 2.0](https://creativecommons.org/licenses/by/2.0/) | [21028-1](https://library.ldraw.org/omr/set/21028-1) ([file](https://library.ldraw.org/media/omr_models/284/21028-1.mpd)) |

The parts in them come from the [LDraw.org Parts Library](https://www.ldraw.org/) by its part authors, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), some of them also under CC BY 2.0. Changes: the models were converted for Brick Work into display files (`.glb`), and the tile (`.webp`) and still (`-still.webp`) pictures were rendered by us from the same models and parts library; they are not photos. The website credits them in the footer of each page with a model and publishes the list as `assets/models3d/CREDITS.txt`. The models and these pictures may be reused under the licences above, with this credit and the changes named. That grants no rights in the designs of the sets or the prints on the parts, which are the LEGO Group's. LDraw.org and the model and part authors do not endorse Brick Work.

## The logo of Back of the Box Builds (`static/brickwork/backoftheboxbuilds.png`)

The logo does not lie in this folder, like the group pictures of the page 3D parts. `static/brickwork/backoftheboxbuilds.png` is the logo of [Back of the Box Builds](https://www.backoftheboxbuilds.com/). It is part of the app and its Docker image, belongs to the site, is used with its permission and is not under the MIT licence. From 1.4.0, Brick Work shows it beside the links to the site's builds (#1343).

Permission was given by Back of the Box Builds, as reported by the repository owner on 2026-12-27. Conditions: credit, and no money made with it. The app, its image and the demo hold no Studio file, PDF or picture of a build. The website's files of two builds are named in the next section.

## Part pictures in the design frames (`design/screens-b/parts-1969/`)

The part pictures in this folder, and in the frames `249` to `254` that show them, are drawn by Brick Work from part files of the [LDraw.org Parts Library](https://www.ldraw.org/) by its part authors, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), some of them also under CC BY 2.0. Changes: each part is drawn as a still picture in one colour. They are design files only, and are not part of the app or its Docker image.

## Group pictures of the page 3D parts (`static/web/toni/parts3d/`)

The 12 pictures in this folder, outside `not-mit/`, are part of the app and its Docker image. They are drawn by Brick Work from part files of the [LDraw.org Parts Library](https://www.ldraw.org/) by its part authors, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), some of them also under CC BY 2.0. Changes: each is a still picture of a part in one colour. LDraw.org and the part authors do not endorse Brick Work.

## Parts of the home page (`ldraw-parts/`)

The 36 part shapes (`.glb`) and their 36 pictures (`.webp`) in this folder are made from part files of the [LDraw.org Parts Library](https://www.ldraw.org/) by its part authors, under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes: the shapes were converted to GLB and rendered for Brick Work. `ldraw-parts/parts.json` names each part's number, name and author; the website publishes the list as `assets/parts/CREDITS.txt`, and its home page carries the credit in the footer.

## Models outside this folder: Back of the Box Builds

These files are in the website's folders, not in this one. They are used with the permission of [Back of the Box Builds](https://www.backoftheboxbuilds.com/), **not** under the MIT licence.

| Files | Model | Builder | Source |
|---|---|---|---|
| `scripts/site/ai-build-off/car-2.ldr`, `car-2-building-steps.pdf` | Car 2 from LEGO Idea Book 6000 | Paul | [pages 2-3](https://www.backoftheboxbuilds.com/book-6000-page-2-3/) |
| `scripts/site/ai-build-off/house-1.ldr`, `house-1-building-steps.pdf` | House 1 from LEGO Idea Book 6000 | Paul | [pages 2-3](https://www.backoftheboxbuilds.com/book-6000-page-2-3/) |
| `scripts/site/build-test/`: the entries `car-2` and `house-1` in `builds.json`, and the pictures `img/car-2-*.webp` and `img/house-1-*.webp` of the original models | the same two models | Paul | the same page |
