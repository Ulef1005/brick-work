# Brick Work brand guide

Brick Work has its own design, outside Toni's World (Ulf, 2026-11-03; ADR 0022). **Direction: B′ Drawer Tag** (approved 2026-11-19): the app is labelled like your drawers. Storage groups sit under violet label tape, found parts are violet, status is told by shape (filled, hatched, dashed) and a word, and the logo's X marks a set or copy not checked yet. Violet is the one accent: for the logo and for found parts in bars. Actions are ink, and each area has one colour field (§ Refresh below, approved 2026-12-31). Ink and a pale grey ground carry the rest (Ulf, for B′: "B it is", "Retire clay", "Yes, X = not checked", "Caps on tape and tabs only"). This guide follows the App Design Standard's order (P1); every section below is approved, light and dark, and records where its files are and which approval carries it ([APPROVALS.md](APPROVALS.md)). The app is rebuilt to it in milestone U: a screen not rebuilt yet still looks as shipped (the v1.3 frames in `screens/`, the rules in [DESIGN-CHECK.md](DESIGN-CHECK.md) § Until a screen is rebuilt). The rules for building with it are the `brickwork-design` skill (`.claude/skills/brickwork-design/SKILL.md`).

**First of three exceptions: the AI Build-Off pages.** The website page `/build-test/` and its match pages below that address do not follow this guide. They are always dark and use the arena look of the AI Build-Off videos: near-black ground, gold slanted capitals, a scoreboard framed with bulbs, a violet and a slate team bar, the arena behind the title. Ulf, 2026-12-23: "for this page a darker background would be a better fit. for this page ignore the brick-work design skill and b build something that firs the build-off competition theme bettter", and "yes" to the frames in `website/build-off/`. Do not "correct" these pages to the tokens, the light theme or the one violet accent. The logo, the header and footer content, § 9 Wording, the 4.5:1 contrast rule and the 44 px targets still hold there. No other page of the website and no screen of the app may use this look.

**Second exception: the story page "The life of a set".** The website page `/life-of-a-set/` gives every chapter its own full-width colour field: yellow #FFC629 at the top, then #F4A9C0, #6A2BD0, #17694F, #EDEEEB, #9CCBF2, #FF9F5A, #C9E265, #B3241A and #C9BDF2. Ink text on the light fields, white on the violet, green and red ones. One rendered castle stands beside the chapters and changes with them. Ulf, 2026-12-24: "Look 2: colour fields" for the look, "Really like the page" for the full page. Do not "correct" the fields to the tokens or to the one violet accent. The fonts, the logo, the header and footer content, § 9 Wording, the 4.5:1 contrast rule, the 44 px targets and reduced motion still hold there. The model credit stands once, in the footer, not at the pictures. The app takes none of these chapter fields; its own header and area fields are in § Refresh below.

**Third exception: the website.** The website pages `/` and `/videos/` use the colour fields of the story page: yellow #FFC629 for the header and the top of the home page, #9CCBF2 for the part encyclopedia, #6A2BD0 for the videos, #F4A9C0 for the life of a set, #EDEEEB for what is new, #17694F for sync and #C9BDF2 for install; `/videos/` stands on #6A2BD0 under the yellow header. Ink text on the light fields, white on the violet and green ones. Every other website page uses the same look, except the AI Build-Off pages (first exception) and the life of a set (second exception; its header is now the same yellow one): every page has the one yellow header (#FFC629), and each area has one full-width colour field: features #9CCBF2, workflows #C9E265, questions #F4A9C0, install #C9BDF2, use-cases #FF9F5A, coming-from #17694F with white text, and changelog, roadmap, about, privacy, impressum and the 404 page #FFC629 (changelog: the headline area only). The rest of a page is white or #EDEEEB, with larger headlines. These pages are always light, except the documentation, which stays white with a yellow bar, keeps its own dark mode and marks the open page yellow. Set models and parts stand on the page as 3D stages that visitors can turn, without a frame. Ulf, 2026-12-30: "the website should a bit fancier overall - also the tutorial videos should live there and the 3d parts should be highlighted as complete Part Encyclopedia", and "A" for the design; "Design is Great - the 3d model should be more featured (more different models, also show a 3d model and part view directly) and reduce the txt quantity" for the look of all other pages, and "Very good!" for the draft with 3D models. Do not "correct" the fields to the tokens or to the one violet accent. The fonts, the logo, the footer content, § 9 Wording, the 4.5:1 contrast rule, the 44 px targets and reduced motion still hold there. The app does not copy these pages; what it takes from them is in § Refresh below.

**Refresh after the 1.4 website (approved 2026-12-31): B, colour fields.** The app takes the website's yellow header (#FFC629, 52 px), one colour field for the page head of an area (Collection: blue #9CCBF2), large tight headlines and ink main buttons; cards are flat and white. Violet stays for found parts in bars. Frames: `screens-c/00-look-sets` and `00-look-set`, light, 1440 and 390; they show the look, not every control, and where they disagree with §§ 3 to 7 below on the look, they win. Manage is lilac #C9BDF2 (approved with frames 265 to 273). Planning is orange #FF9F5A (approved with frames 274 to 281). Text on a field is always ink. Chosen chips and segments, tab underlines, switches, checkboxes, icons and links are ink as well, never violet. Not yet approved: the colour of Workbench (until then its pages have no field) and the look in dark mode (until then dark keeps its B′ colours). Not yet built: the app looks as B′ until the slices of #2101 are merged, and no release is made between them. Where a sentence below still describes violet as the colour of an action or a choice for a shipped screen, this section wins.

## SUCCESS

Hichert's SUCCESS governs this whole design, not only its charts. How Brick Work meets each rule, in one line each:

- **Say:** every screen states its one message in its heading, often as the answer itself ("3 of 7 sets incomplete", "10 parts missing, 4 in loose stock"); the primary action is the one ink button.
- **Unify:** one bar language everywhere (violet found, hatched missing, dashed still to check, dotted lent), one label tape for every storage group, one status family by shape, one word per thing ("Copy 1", "Workbench · Orders").
- **Condense:** the content fills the screen; chrome is one app bar, one row of pages and 1 px hairlines; numbers sit in mono beside what they count.
- **Check:** bars start at zero and are to scale, percentages come from the same numbers, no minus before a number, every text pair passes 4.5:1 in light and dark, and violet is never used for something that is not found or complete; only the logo is violet too.
- **Express:** shape for status, tape for a place, cells for parts, a stepper for a count, a switch for on and off, a segment for one of few, tiles where you recognise a thing by its picture.
- **Simplify:** no shadows except sheets and the scrim, no gradients, no icons without a job, no second accent beside violet (the yellow header and the area fields are grounds, not accents); the X has one meaning.
- **Structure:** each screen in the task's order (the copy, then its parts, then its money; choose, then review); one grid, one column on the phone; tokens grouped by role.

Approval: the step 7 line in APPROVALS.md. Each section below ends with a **SUCCESS** line naming the rules it carries most.

## 1. Logo

**The mark (approved, W1 of logo round 4).** Three stud-less plates laid in a bond, one over two, all one unit placed only by transforms, in Violet `#7334CF`. A white X is cut out of the top plate's upper-right corner (a mask, not a painted X): it marks a new brick and always shows the ground behind it. The wordmark is "brick work", lowercase, in Outfit SemiBold (SIL OFL 1.1), set as outlines in ink `#111214`, to the right of the mark at 56 units on the mark's 100-unit box.

**Variants (logo round 5).** Every file is generated by `sources/logo/brand_logo.py` from one source; never edit one by hand.

| Variant | File in `logo/` | Use |
|---|---|---|
| LG01 primary lockup, on light | `lockup-horizontal.svg`, `lockup-horizontal-light.png` | Default wherever the name is shown |
| LG02 mark alone, on light | `mark.svg` | Where the name is already on screen |
| LG03 on dark grounds | `lockup-horizontal-dark.svg`, `lockup-horizontal-dark.png`, `mark-dark.svg` | Mark `#B995F6`, name `#EDEDEF` |
| LG04 on the brand field | `lockup-brand-field.svg` | All white on violet: headers, splash, slides |
| LG05 one colour, ink | `lockup-mono-ink.svg`, `mark-line.svg` | One-colour print and labels |
| LG06 one colour, white | `lockup-mono-white.svg` | Photos and dark prints where violet does not hold |
| LG07 small mark | `mark-small.svg`, `mark-small-dark.svg`, `../app-icon/favicon.svg`, `favicon-16.png`, `favicon-24.png` | Below 32 px the X is dropped (the app bar's 24 px mark, tab icons) |

**Clear space:** one top-plate height (26.3 units on the 100-unit box) on every side of the visible plates. **Minimum size:** the mark with the X from 32 px; below that the small mark without the X; the lockup from 120 px wide. **Misuse:** never recolour the plates outside the variants, add studs, move, enlarge or recolour the X, paint the X on instead of cutting it, rotate or stretch the mark, set the name in another face or case, or place the light lockup on a ground that fails contrast.

**SUCCESS.** Say: one idea, brick work laid as a bond, with the X for a new brick. Unify: one mark everywhere; variants differ only in what the ground demands. Condense: no detail lost at 16 px, because the small mark drops the X there. Check: clear space and minimum size are set, the mark is never distorted, every variant passes contrast on its ground. Express: the form carries the app's idea and its X. Simplify: three plates and a cut, no flourish. Structure: one lockup structure, mark then name.

Approved: the mark and lockup in round 4, the variants, clear space, minimum sizes and misuse in round 5 (review artifact https://claude.ai/artifact/LVHh16j6JvBvvLz7YawPoA, versions 4 and 5). The cross-stitch mark it replaces is kept in `logo/retired/`, never served.

## 2. App logo

The white mark on a violet tile (`#7334CF`, corner radius 22.5 % of the side, mark at 66 %), generated by `sources/logo/brand_logo.py` into `app-icon/`: `app-icon.svg` (any), `icon-maskable.svg` (full bleed, mark at 52 % inside the 80 % safe zone), `icons/icon-{120,152,167,180,192,512,1024}.png`, `icons/icon-maskable-{192,512,1024}.png`, favicons (`favicon.svg` and 16 and 24 px without the X, 32 and 48 px with it, `favicon.ico` with 16, 32 and 48), and the splash screens in `splash/` (the mark on paper `#F8F8F6`, or in `#B995F6` on `#1F2322`, its box 30 % of the screen's short side). `sources/logo/manifest-snippet.json` gives the icon list and colours for the app's own `static/brickwork/manifest.webmanifest`. `head-block.html` keeps the app's head tags. The cross-stitch icon set is in `app-icon/retired/`, never served.

Approved in logo round 5 (review artifact https://claude.ai/artifact/LVHh16j6JvBvvLz7YawPoA, version 5). The device-sized splash screens and the 48 px favicon are derived from the approved 512 px splash and favicons, not separately approved. The splash grounds are the manifest values, light #F8F8F6 and dark #1F2322 (Ulf, via wiki-agent, 2026-11-19: "Align to the manifest (Recommended)"; "Manifest dark #1F2322 (Recommended)").

## 3. Colour

The roles and their values, light (round 2, R2-03) and dark (the dark round, D-01). The values live in `sources/b/b_frames.py` (`TOKENS`, `DARK`); the app's token layer (`tokens/brickwork-tokens.css`, served as `tokens-v2.css`) serves them, light and dark, since #492 part 1 (PR #539).

| Role | Light | Dark | Job |
|---|---|---|---|
| `--tw-bg` | `#EDEEEB` | `#161918` | ground |
| `--tw-surface` | `#F8F8F6` | `#1F2322` | cards, bars, the tab bar |
| `--tw-surface-2` | `#E3E5E1` | `#292E2C` | wells |
| `--tw-divider` | `#C9CDC8` | `#3E4442` | 1 px hairlines; the ground while pressed (§ 6) |
| `--tw-rule` | `#1A1E1E` | `#E3E6E2` | the 1.5 px rule under headers, tiles and the app bar |
| `--tw-text` | `#1A1E1E` | `#E3E6E2` | ink; also chart bars (§ 10) |
| `--tw-text-2` | `#434A4A` | `#BAC1BD` | secondary text |
| `--tw-text-muted` | `#59615F` (5.5:1) | `#9AA29E` (6.8:1) | muted text |
| `--tw-accent` | `#7334CF` | `#C080FE` | violet: identity, found, complete; for actions and choices only until #2101 is built |
| `--tw-accent-soft` | `#F0EAFB` | `#2F2547` | selected rows, the X chip, a chosen source (ink after #2101) |
| `--tw-accent-text` | `#7334CF` | `#C080FE` | links until #2101 is built, then ink and underlined |
| `--tw-on-accent` | `#FFFFFF` (6.7:1) | `#161918` (6.5:1) | text on violet: white in light, ink in dark |
| `--tw-focus-color` | `#1A1E1E` | `#E3E6E2` | the 2 px focus ring, never violet |
| `--tw-danger` | `#8B4F54` | `#E8A3AA` | errors only, always with a word |
| `--tw-field` | `#FFFFFF` | `#101312` | fields |
| `--tw-tile` | `#FFFFFF` | `#E4E6E2` | picture tiles |
| `--tw-tile-ink` | `#59615F` | `#4A524F` | alt text on a tile |

Success, warning and info have no colours: status is shape and a word. Every text pair passes 4.5:1 and every UI part 3:1 in both themes. Every colour is checked against the 30 most-used LEGO part colours (ΔE OKLab under 0.10 and hue within 20° is rejected), so a violet bar never reads as a violet part. That rule is why dark has two violets on purpose: the logo keeps its approved on-dark `#B995F6` (LG03), and the accent is `#C080FE`, because `#B995F6` sits too close to LEGO Medium Violet `#9391E4`.

**Web manifest.** Its theme and background colour is the app bar surface `--tw-surface`, `#F8F8F6` (W-Q7). A manifest holds one value, so the dark `#1F2322` is the app's `<meta name="theme-color" media="(prefers-color-scheme: dark)">`. The snippet is `sources/logo/manifest-snippet.json`.

**Pictures.** Catalogue pictures sit on white tiles in light. In dark the tile is `#E4E6E2` and the picture is multiplied onto it (`mix-blend-mode: multiply`), so its white ground takes the tile's colour (Ulf, dark round: "B"). The user's own photos (a copy's photos, Part Spotter's "Your photo") are never blended, inverted or filtered. The tile stays as it is for U (#526 round, W-Q5 option (a)); taking the white ground off the pictures (#516, edge matting at fetch time, then tiles matching the page) is a later option in milestone T, with Ulf's approval.

SUCCESS: Say (violet means found), Unify (one role, one token, the same names light and dark), Check (every pair's contrast recorded and passing), Express (colour for meaning only).

## 4. Type

Approved for B′ (round 2, R2-03): IBM Plex Sans for text, IBM Plex Sans Condensed in capitals for tape, tabs and small section labels only, IBM Plex Mono for numbers, codes and set numbers (tabular). Set names and headings are sentence case. The files and their licence are in `fonts/` (`fonts/README.md`). The app serves IBM Plex since #492 part 1 (PR #539); Inter and Geist Mono remain only on the printed labels and the website, and Patrick Hand only on the website. SUCCESS: Unify, Structure.

## 5. Layout

The header, page head, headline sizes and cards follow § Refresh above; the rest of this section stays. Approved for B′ (round 2, R2-01): four tabs across the top (Collection, Workbench, Planning, Manage), the open group's pages in a row under them; on the phone the same four groups in the tab bar and the group's pages as a scrolling row, 40 px high on the phone (content height, as shipped and measured). The lockup at 32 px leads the app bar. Every page opens with its group and page in small capitals above the heading ("Workbench · Orders"). Radii 3, 4 and 8 px; 1 px hairlines and a 1.5 px ink rule under headers, tiles and the app bar; 44 px targets, 52 to 56 px for the main phone action. The phone app bar's icons sit 1.5 px off the frame's position (accepted). Desktop puts a list beside its detail where the decision needs both (Build Scout, Storage, Orders, Order missing parts); the phone shows one step at a time and puts sticky bars above the tab bar, never over it. Frames: `screens-b/`. SUCCESS: Condense, Structure.

## 6. Components

Since § Refresh above, the main button is filled ink (dark grey while pressed), and every chosen or open control is ink. Approved for B′ (round 2, R2-04; round 6), with violet where § Refresh now says ink: primary and secondary ink-outline buttons, the ink focus ring (2 px, 2 px offset), tabs, label tape, tags and dashed tags, the X chip for "not checked" (the logo's X on a violet square, white in light and ink in dark; a thin line X without a square means close or stop), progress per copy to scale, one cell per part, fields (sheet: `screens-b/00-components/`); the switch, the checkbox, the source choice, the hatched status tag ("Incomplete", "3 short"), the part colour chip, the bottom sheet and the chart bars (sheet: `screens-b/00b-components-2/`). A choice among a few (segments: Drawers/Ledger, Copy 1/Copy 2, All/BrickLink/Pick a Brick) shows the chosen one as filled ink (the source choice of two on Order missing parts is the exception: chosen in soft violet, R6-01); a row of pages (the sub row, the top tabs) shows the open one as ink text with a violet underline and no fill. A field in a form or dialog is 44 px high. The sync components of N round 1 (NC-01 to NC-06): the step bar, the radio row, the select field, the filter chip, the three-way choice and the info box (`screens-b/17` to `24`, built in `sources/n/n_frames.py`). The stepper (− count +) and the colour block in the part's own colour come from Set Inspector (round 3). While pressed, light and dark (#1787): the violet button turns to the ground `--tw-text` with text in `--tw-bg`; outline buttons, rows, tabs and text links get the ground `--tw-divider` with text in `--tw-text`; a filled ink segment gets the ground `--tw-text-2` with text in `--tw-bg`. SUCCESS: Unify, Express, Simplify.

## 7. Screens

Every B′ screen in `screens-b/`, one folder per screen, light and dark at 1440 and 390 (`<theme>-<width>.html` and `.png`; `52` is drawn at 390 only). The generators are `sources/b/b_frames.py` (`01` to `16`), `sources/b/frames_404.py` (`50` to `53`), `sources/b/wl_frames.py` (`59` to `62`), `sources/b/edit_frames.py` (`63` to `65`) and, for commission N, `sources/n/n_frames.py` (`17` to `24`), `n2_frames.py` (`25` to `36`, `41` to `49`), `n3_frames.py` (`54` to `58`), `n4_frames.py` (`66`), `n5_frames.py` (`67` to `69`), `n6_frames.py` (`70` to `77`) and `n7_frames.py` (`78` to `96`), and, for commission X, `sources/x/x_frames.py` (`97` to `108`), `x2_frames.py` (`109` to `120`), `x3_frames.py` (`121` to `129`), `x4_frames.py` (`130` to `135`), `x5_frames.py` (`136` to `140`) and `x6_frames.py` (`141` to `147`). Each has a `check` step: HTML byte for byte, PNGs within 0.1 %.

| Folder | Screen | Round |
|---|---|---|
| `01` to `03` | Tools & Admin, Settings, Find instructions | 2 |
| `04`, `05`, `08` | Sets, Sets without storage, Sets empty | 3 |
| `06`, `07` | Set Inspector, Part Runner | 3 |
| `09` to `11` | Matchmaker, Build Scout, Storage | 4 |
| `12` to `16` | Set detail, Part Spotter, Lot Sorter, Order missing parts, Orders | 6 |
| `17` to `24` | Sync hub and the Rebrickable page with its six steps | N round 1 |
| `25` to `36`, `41` to `48` | Brickset, BrickLink, Brick Owl, Import & export, the complete export, when a run stops, the source of a row and the label of a pulled copy (#551, #531, #489) | N round 2 |
| `49` | Storage in Select mode (N2-25, #500) | N round 2 |
| `50` to `53` | System pages: the three 404 pages the app rotates, the 500, the allocation line at 390, the offline page | #503 system pages |
| `54` to `58` | The states of a sync run: a site asks us to wait, the day's budget used up, rows waiting for your choice, a long run, nothing to sync | N round 3 |
| `59` to `62` | Wishlist (tiles, list, empty) and Wishlist detail (#654, #655) | U follow-up |
| `63` to `65` | Edit set, Edit wish, Build Scout before a scan (#667 to #670) | U follow-up |
| `66` to `77` | A run applying in one request; Brickset and Brick Owl steps and results, the BrickLink result; Import and Export | N round 4 |
| `78` to `93` | The added-via source on stock and wishes, BrickLink prices, each import and export format, the re-import result | N round 5 |
| `94`, `95` | A run applying (#685), approved to replace `23` and `57`; both folders stay, `23` as the target of the progress view, and `57` carries the restart copy of round 6 | N round 5, copy in round 6 |
| `96` | The run a restart interrupted | N rounds 6 to 8 |

Every other shipped screen is **tokens only** (round 5, #501): it keeps its layout and every control and is rebuilt through the tokens and components above, on the approved frame its row names (`screens-b/BUILD-NOTES.md`). Each round's differences from the shipped screens (what changed, what is kept, the phone) are in `screens-b/BUILD-NOTES.md`. Other widths are built from the two approved ones. The v1.3 frames in `screens/` stay the record of the shipped app until each screen is rebuilt. SUCCESS: all seven, per screen, in each round's review.

## 8. Icons

The UI icons keep the shipped set (1.6 px stroke, round caps and joins, 24 px grid) in `components/icons/` (served from `static/brickwork/icons-ui/`, generated by `scripts/brand_assets.py`); B′ adds no icon and changes none: the phone tab bar uses the shipped group icons (`sets` Collection, `tools` Workbench, `price` Planning, `manage` Manage); the frames draw stand-ins of the same weight there, and the app keeps its own files. An icon takes the text colour of what it sits in and never carries a status or a meaning of its own; the X chip is not an icon but the logo's X. SUCCESS: Unify, Simplify.

## 9. Wording

- **Voice:** English, short, sentence case, bare counts, mid-dots, no exclamation marks, no superlatives, no "private" (say "free and open source"); capitals only where they mimic labels (tape, tabs, small section labels).
- **Category line:** "Free, self-hosted workbench for your brick collection, synced with Rebrickable, Brickset and more." under the lockup on the README, as the site's first sentence, on the social preview and at the start of the Unraid overview; the tagline "Don't just manage your collection. Work with it." stays (Ulf to brick-work-marketing, 02.12.: "Workbench, synced (Recommended)", from v1.2.1; it replaces line A of 19.11., "Free, self-hosted app for your brick collection and its missing parts.").
- **Names:** Collection, Workbench, Planning, Manage; Part Spotter, Set Inspector, Lot Sorter, Part Runner, Matchmaker, Build Scout, Orders, Storage; Storage index (the storage places beside Sets); Drawers and Ledger (the Sets view switch); "Copy 1", "Copy 2" for copies; "Official instructions" and "Rebrickable" for the instruction links. The name is "Brick Work" in running text; lowercase "brick work" only in the logo. Never the word "LEGO", except in the trademark disclaimer "Not affiliated with the LEGO Group."; in running text say "brick collection", never "LEGO" as a noun. Exception, the question pages (#544): "LEGO®" as an adjective in titles, H1s, descriptions and text, with ® on every use, never in a URL, the long footer disclaimer on the page; "the LEGO Group" as in the disclaimer. Everywhere else "brick collection".
- **Fixed lines:** the AI disclosure "Built with Claude Code; I review it and use it daily." and the trademark disclaimer above, word for word wherever they appear. The site footer uses the long disclaimer (website exception 2), word for word as the footer of `scripts/build_site.py` carries it, starting "Brick Work is an independent project and is not affiliated with the LEGO Group".
- **Numbers:** no minus before a number ("245 parts missing", not "−245 parts"); nothing counted is "0 of 0" ("no figures"); money currency first, unspaced (`€8.53`), with its age.
- **Empty states and errors:** say what is empty, what still works and one way out; errors in words, with "Nothing was changed" when nothing was.
- **Words:** one term for one thing, in the app, its messages and the user docs.

| Term | Meaning | Never |
|---|---|---|
| price missing | A line or an item has no fresh price, so it is left out of the sum | "needs evidence", "unpriced", "not priced", "price unknown" |
| copy | One set you own: "Copy 1", "Copy 2" | "exemplar", "specimen", "owned instance", "collection instance" |
| loose stock | Parts and figures you own outside a copy; "loose parts" is right where only parts are meant | "loose inventory", "spare stock", "stockpile" |
| wish | One thing you want, on a wishlist | "wish list" (two words), "want list" |
| alternate model | Another model built from the parts of one set | "alternate build", "alternative model", "alternative build", "alt model", "B-model" |
| damaged | The part is there and cannot be used as it is | "broken part", "faulty part", "defective part", "part defect" |
| missing | The part belongs to the copy and is not there | "lost part", "absent part", "part not present", "parts not present" |
| build state | Where a copy stands: sealed, built, in progress, disassembled or parted out | "assembly status", "construction state" |
| sealed | The box has not been opened; it comes from the completeness of the copy | "unopened", "MISB" |
| built | The copy is put together | "assembled" |
| build in progress | The copy is being built; "In progress" alone is right where "Build state" stands beside it | "under construction", "WIP" |
| disassembled | The copy is taken apart, its parts kept together | "taken down" |
| parted out | The parts of the copy may go into other builds | "broken up", "scrapped" |
| value of its parts | What the parts of a copy are worth one by one; only the parts present count, so the Sell card says "Value of the parts present" | "parted-out value", "part-out value" |
| backlog | The sets with a copy that is sealed or disassembled | "pile of shame", "to-do sets" |
| donor | A copy that is parted out and kept, so other builds can take its parts | "parts donor", "source copy" |
| lent | Parts of a donor that went into another build or into loose stock and are to come back, also when that build is deleted since | "borrowed", "on loan" |
| lend | Give parts of a donor to another build or to loose stock; they are to come back. Parts from loose stock are given ("Give 1"), not lent | "borrow", "loan" |
| taken from | The place a found part comes from: a donor, or not from a donor | "sourced from" |
| copies, counted on top | In Build Scout's "Parts from": donor and disassembled copies, added to the chosen loose stock | "extra sources" |
| needs back | How many parts of a donor are lent | "outstanding", "owed" |
| not coming back | Ends the lending of a line; the part then counts as missing in the donor | "write off", "written off" |
| dissolve | Move all parts of a copy to loose stock and take the copy out of the collection | "break up", "scrap" |
| part out | Let the parts of a copy go into other builds; the app then asks whether to keep the copy as a donor or dissolve it | "strip for parts" |
| keep as donor | Part out a copy and keep it in the collection, so its parts can be lent | "mark as donor", "save as donor" |
| available parts | The parts of a donor that are present, not damaged and not lent | "unlent parts" |
| return | Put the lent parts of a line back in the donor; they leave the build or loose stock they went to | "hand back" |
| return all | Return every lent line of a donor at once; a refused line stays lent | "return everything" |
| show lent parts | Goes to the donor box on the page of the set, where the lent parts are listed | "view lent parts" |

A phrase in the last column counts as whole words, in any case, also with a plural "s" at its end. Names in code, the API and the command line stay as they are. Allowed, because they mean something else:

- **Licence**, with c, is the label and the noun in the app; "License" stays only in names, such as the file LICENSE.
- **MOC:** a model someone designed; an alternate model is built from the parts of one set. The tag "MOC" marks a custom set, which has its own number and parts list, your own design included; an alternate model belongs to its set and never carries the tag.
- **Lost Parts**, one **Lost Part**, with both capitals: Rebrickable's list and an entry on it.
- **wanted list**, **wanted set:** the names BrickLink and Brickset use.
- **inventory:** the list of what goes into a set, and "Inventory order".
- **this instance**, **read-only instance:** the installation of the app.
- **No price paid**, and **no price** on a wish or a shop: nothing was entered or offered.
- **gap:** missing and damaged together.
- **Parted out**, **Part out**, **Donor** and the like as a status name in Order missing parts: a user's own label, not the build state.
- **part-out value** in the API, the code, the API docs and the website's search pages, where it is explained once as the value of its parts. **Part out** as the activity stays right everywhere.
- **assembled**, about a figure or a part made of several pieces, in developer pages and code.

SUCCESS: Say, Simplify.

## 10. Data and charts

The IBCS notation of the design builder's `base/charts.md`, on B′: bars start at zero on one shared scale and are drawn in ink (`--tw-text`: 14.4:1 on the light ground, 14.1:1 on the dark); violet only where a bar means found or complete; a status breakdown uses the status shapes (complete violet, incomplete hatched, not checked dashed; in a bar of parts also lent, dotted); a long tail folds into one outlined row; titles state the takeaway from the data ("3 of 8 copies are incomplete"), neutral when there is none. The charts the app draws: Statistics (completeness, theme, storage, place), the per-copy and coverage bars, Set detail's price history (an ink line with its high and low) and range bar (ink band, tick at the average). B′ has no good or bad colours; a variance is a word and a sign-free number. Approval: round 5 (ink bars, "Approve list, draw round 6"), the sheet in step 7. SUCCESS: Check, Express, Condense.

## 11. Approvals

See [APPROVALS.md](APPROVALS.md).
