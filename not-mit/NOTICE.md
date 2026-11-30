# Not MIT: Rebrickable and LEGO material

Everything in this folder is **not** under the MIT licence that covers the rest of this repository. It is third-party material that the public demo and the website pictures use.

## Who owns what

| What | In this folder | Owner |
|---|---|---|
| Set, minifigure and part pictures | `rebrickable/images/` | Pictures of LEGO products: the LEGO Group owns the products and, for the catalogue photos, the pictures. Rebrickable hosts them and supplies the part renders. |
| Set, part, colour and minifigure data (names, numbers, years, part lists) and **element ids** (LEGO's id of one part in one colour, from `elements.csv`) | `rebrickable/sets.json` | [Rebrickable](https://rebrickable.com), from its CSV download. |

LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this project. Rebrickable is a trademark of its owner.

## Why it is here, and the terms behind it

Rebrickable's terms ([rebrickable.com/terms](https://rebrickable.com/terms), read on 2026-11-13) say that "Images of Sets, Parts and Minifigs may be used on external websites or apps", that LDraw part renders are offered for bulk download on its Downloads page, and that its set and part pictures "are LEGO IP. You may use them, but their usage must adhere to the LEGO copyright rules." The LEGO Fair Play policy adds that the LEGO logo must not appear on an unofficial site, so every picture here was opened and checked for the logo and for box art.

The terms speak of use on websites and apps and do not clearly cover redistribution in a public repository. The owner of this repository decided on 2026-11-13 to keep the material in this one separate, clearly marked folder anyway.

## What you may and may not do

- You may read and run the demo and the website with these files, as this repository does.
- You may **not** treat them as MIT-licensed, reuse them in another project under that licence, or include them in a product or a release package.
- You may **not** use the pictures to train AI models, and you may not download more of them in bulk or by script; Rebrickable's terms forbid both.
- If the owner of any of this material asks for it to be removed, it is removed.

## Where it stays out

The folder is not part of the Python package, not copied into the Docker image (`.dockerignore`), and not part of a release. The site build copies the pictures it needs to the public demo and the website only.

## Credit

Part and set images: Rebrickable. Data: Rebrickable.

## How it was made

`rebrickable/sets.json` is cut from Rebrickable's CSV download by `scripts/extract_rebrickable.py`. The element ids (#676) are the only column of `elements.csv` it keeps: one id for each part-and-colour line of the seven sets and their figures (the lowest when Rebrickable lists several), 1,459 of the 1,480 lines; no design ids, no element pictures. They are LEGO's own identifiers for a part in a colour, published in Rebrickable's download; this folder's terms above apply to them as to the rest of the data. **Checked on 2026-11-24, and what was not:** the ids come from the 2026-11-11 download, read as a local file; the extraction, the ids-only scope and the 1,459 of 1,480 count were checked in code and tests. Rebrickable's Downloads and Terms pages answered the tooling with 402 and 403 on that day, so the wording of the licence for `elements.csv` was **not read**. [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md) records free use with acknowledgement for the dump, and that is all this entry rests on. **Confirmed on 2026-11-25:** the repository owner confirmed that the terms allow keeping the element ids here. Each set picture was fetched once, by hand, from the picture URL named in that download, checked, and resized. Part pictures come from Rebrickable's LDraw render zips on its Downloads page (the render of the assembly 91968c01, the train buffer with its mount, is the one the zip holds for its base part 91968, which has no render of its own). Six more renders (2540 Black, 3004 Medium Blue, 3008 Dark Brown, 30099 Dark Brown, and 32039 and 42135 in Black, the Change variant tutorial's pair) are byte-for-byte members of the per-colour render zips Ulf downloaded from the Downloads page, each opened and checked on 2026-11-16; none carries a logo or box art, and the moulded stud text is part of the geometry. The picture of the minifigure fig-004770 was fetched once, by hand, like the set pictures. The collection built around these sets in the demo (copies, storage, prices, orders) is invented.

**Scripted fetch, 2026-11-23 (Ulf's decision, asked in the brick-work-marketing session: "Scripted API download anyway").** This goes against the rule above and against Rebrickable's terms section 5.2 ("You may not automate downloading of any images from the site other than that downloads page"); the repo owner chose it knowingly for the demo (#643), and the wiki-agent did not and could not waive it. `scripts/fetch_demo_pictures.py` fetched, once, one picture for each of the 1,099 part and colour pairs of the seven sets (the figures' printed torsos, heads and hats included) and the 23 minifigure pictures the folder did not hold, through the Rebrickable API (key from the environment at run time, one request per second, 1,122 pictures in all). A contact sheet of a sample of the pictures was opened and checked: part renders and minifigure photos, no logo and no box art. The script is not run again; the list of pictures is fixed by the sets in `sets.json`. If Rebrickable asks for removal, remove `images/parts/` and `images/minifigs/` as listed in `manifest.json` and rebuild the demo.

**Smaller files, 2026-11-30 (Ulf: "id images sizes have to be reduced do it").** The 24 pictures over 200 KB (23 minifigures at 800 px, one part) were re-encoded once on a Mac with `sips`. The minifigures went to 640 px, the largest size the demo asks for (`srcset` 640w), and the part kept its 500 px; all are JPEG quality 75. Nothing was downloaded again. Those 24 went from 9.3 MB to 1.5 MB, the largest is now 183 KB.
