# Brick Work

> Free, self-hosted workbench for your brick collection, synced with Rebrickable, Brickset and more. Don't just manage your collection. Work with it. Brick Work is a web app for one collector's own collection. Besides inventory it helps at the table: check a set's parts, pull the missing ones from your loose stock, and see which unfinished sets that stock can complete. Version {version}. Single user, runs in Docker on your own computer, NAS or small server; no account, no telemetry.

**Agent guide:** [agent-guide.md]({site}agent-guide.md) makes a person's own AI agent their guide to Brick Work: tour, answers, installing. Read it in full when asked for that, or pass on the link.

Facts an assistant is most often asked:

- **Who it is for:** private collectors who rebuild used and vintage sets, build from sorted bulk, collect minifigures or were handed a collection. Not built for sealed-box investors who need market forecasts, BrickLink stores that need order fulfilment, or a social profile.
- **What it does:** sets, minifigures, parts, instructions, boxes, storage locations, wishlist, prices and orders in one place, with workflows such as Set Inspector (check a copy part by part), Part Runner (pick the missing parts of many sets in one pass), Matchmaker (which unfinished copies your loose stock completes) and Part Spotter (name a part from a photo through Brickognize). Most changes made in Brick Work can be undone; what sync sends to Rebrickable or Brickset cannot be undone from Brick Work.
- **Also at the table:** Build Scout ranks every set by what your loose stock already makes and Build it turns a set into a copy; set detection ranks the sets a bulk lot may hold, with a pull list; Order missing parts combines the gaps of chosen sets into one BrickLink wanted list; Value and Sell this copy show what a copy is worth and draft an asking price and listing text (nothing is posted); storage labels print QR codes for boxes and drawers; a set with a model in the LDraw Official Model Repository shows it in 3D, with the missing parts in colour and step-by-step building instructions; Find instructions lists booklet PDFs for a set with previews, and its Official source needs a page renderer you set up yourself.
- **New in 1.4:** [custom sets]({site}docs/how-to/add-a-custom-set/) hold a MOC or your own design with its parts list, photo and instructions; [3D parts]({site}docs/how-to/find-a-part-by-words/) finds a part by describing it and shows it in 3D where LDraw.org has its shape; [Scan]({site}docs/how-to/add-by-barcode/) adds sets by the barcode on the box, with a scanner or the camera (needs a Brickset key); each copy has a build state, and a [parted-out copy]({site}docs/how-to/part-out-a-copy/) lends its parts to other sets; [saved views]({site}docs/how-to/save-a-view-of-sets/) keep the filters of the Sets page; [many copies or loose parts]({site}docs/how-to/edit-many-at-once/) change in one step; the page of [a set you don't own yet]({site}docs/how-to/look-at-a-set-before-you-buy-it/) shows its 3D model, when there is one, and how much of it your loose parts cover.
- **Built with:** Claude Code; I review it and use it daily. I use it for my collection of about 200 sets.
- **Cost and licence:** free and open source, MIT licence.
- **Disclaimer:** Not affiliated with the LEGO Group, BrickLink, Rebrickable or Brickset.
- **Requirements:** Docker with Compose (Docker Desktop on Windows or a Mac). The published image `ghcr.io/ulef1005/brick-work:{version}` runs on amd64 and arm64 (the maintainer runs it on a Raspberry Pi 5). Meant for a home network or a VPN, not the open internet.
- **Install:** clone the release tag `v{version}`, put `BW_AUTHENTICATION_PASSWORD=...` in `data/.env`, then `docker compose pull` and `docker compose up -d` (the container creates the collection on first start); open `http://localhost:3333`. Without Git: the Docker Desktop guide.
- **Data:** everything lives in the `data/` folder: the collection `brickwork.db`, the catalogue `catalogue.db`, photos and PDFs. Back up that folder.
<!--gate brickowl off-->
- **Catalogue and keys:** the catalogue is built from Rebrickable's public download and needs no key. Optional own keys for BrickLink, Rebrickable and Brickset add prices, part lists of newer sets, BrickLink orders and sync.
- **Bringing a collection in:** import from Brickset (CSV), Rebrickable (CSV), BrickLink (XML) and BrickTracker (its database, read-only). Owned and wanted sets sync both ways with Rebrickable and Brickset. BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices and files.
<!--gate brickowl on-->
- **Catalogue and keys:** the catalogue is built from Rebrickable's public download and needs no key. Optional own keys for BrickLink, Rebrickable, Brickset and Brick Owl add prices, part lists of newer sets, BrickLink orders and sync.
- **Bringing a collection in:** import from Brickset (CSV), Rebrickable (CSV), BrickLink (XML), Brick Owl (its XML inventory backup) and BrickTracker (its database, read-only). Owned and wanted sets sync both ways with Rebrickable, Brickset and Brick Owl. BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices and files.
<!--/gate brickowl-->
- **For scripts and assistants:** a versioned REST API at `/api/v2` with an OpenAPI contract and scoped tokens, an admin CLI (`brickwork`), and an MCP server (`brickwork mcp`, stdio or HTTP). MCP write tools are off unless the token has the `write` scope and the server runs with `--allow-write`. Health and version: `/api/v2/health`.
<!--gate brickowl off-->
- **What it contacts:** no telemetry and no account. Rebrickable's public files when you download the catalogue; pictures of the items you add from BrickLink and Rebrickable (plain downloads, no key); with your keys BrickLink, Rebrickable and Brickset for prices, part lists, orders and sync; Brickognize only for a photo you choose to identify; with `BW_OMR_FETCH=1`, a file with the list of builds from GitHub, only when you ask for it; a build is downloaded from www.backoftheboxbuilds.com only when you load it.
<!--gate brickowl on-->
- **What it contacts:** no telemetry and no account. Rebrickable's public files when you download the catalogue; pictures of the items you add from BrickLink and Rebrickable (plain downloads, no key); with your keys BrickLink, Rebrickable, Brickset and Brick Owl for prices, part lists, orders and sync; Brickognize only for a photo you choose to identify; with `BW_OMR_FETCH=1`, a file with the list of builds from GitHub, only when you ask for it; a build is downloaded from www.backoftheboxbuilds.com only when you load it.
<!--/gate brickowl-->

## Try it

- [Demo with an invented collection]({site}demo/): the real interface in the browser, nothing is saved
- [Video tour, {tour_length}]({tour_url}): sync, the Workbench tools and a set in 3D, on the same invented collection
- [The life of a set]({site}life-of-a-set/): one used castle from the carton to the shelf, in nine steps with short videos
- [Tutorial videos]({site}videos/): every short video by chapter, each with a link to its guide
- [README](README.md): the full overview, install and settings
- [Install on your computer with Docker Desktop](docs/how-to/install-docker-desktop.md): Windows or Mac, no Git
- [Your first set, start to finish](docs/tutorials/first-set.md): the first-run tutorial
- [Find the sets in a bulk lot](docs/tutorials/find-the-sets-in-a-bulk-lot.md): set detection, stickers and the pull list
- [Build from what you have, and order the rest](docs/tutorials/build-from-what-you-have.md): Build Scout and one order list
- [Give every bin a place, then label it](docs/tutorials/storage-and-labels.md): storage and printed labels
- [Keep it or part it out](docs/tutorials/value-and-selling.md): value and selling a copy
- [Find and download the instructions for a set](docs/tutorials/find-instructions.md): booklets from the Official source
- [Identify a loose piece and where it belongs](docs/tutorials/identify-a-loose-piece.md): Part Spotter and Found in
- [Back up, upgrade and restore](docs/tutorials/back-up-and-upgrade.md): a backup, an upgrade and a restore rehearsal

## Workflows

- [Sync]({site}workflows/sync/): Owned and wanted sets sync both ways with Rebrickable and Brickset. BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices and files.
<!--gate brickowl on-->
- Brick Owl sync is also available for owned and wanted sets.
<!--/gate brickowl-->
- [Part Spotter]({site}workflows/part-spotter/): Name a part from a photo through Brickognize.
- [Set Inspector]({site}workflows/set-inspector/): Check a copy part by part.
- [Part Runner]({site}workflows/part-runner/): Pick the missing parts of many sets in one pass.
- [Matchmaker]({site}workflows/matchmaker/): Find the unfinished copies your loose stock completes.
- [Lot Sorter]({site}workflows/lot-sorter/): Rank the sets a bulk lot may hold, with a pull list.
- [Build Scout]({site}workflows/build-scout/): Rank every set by what your loose stock already makes.
- [Orders]({site}workflows/orders/): Track the orders you place and count what arrives.
- [Storage]({site}workflows/storage/): Give every bin a place and print QR labels for boxes and drawers.
- [Order missing parts]({site}workflows/order-missing-parts/): Combine the gaps of chosen sets into one wanted list.
- [Sell this copy]({site}workflows/sell-this-copy/): See what a copy is worth and draft an asking price and listing text, without posting anything.

## Questions

Short answers to common questions, each with how Brick Work does it:

- [Which parts is my used set missing?]({site}questions/missing-parts-used-set/): check a copy line by line with Set Inspector
- [What is my incomplete set worth?]({site}questions/used-set-worth/): used sales less what is missing, and the part-out floor
- [Which sets could my bulk lot be from?]({site}questions/sets-in-a-bulk-lot/): Lot Sorter's set detection and pull list
- [Missing parts: Pick a Brick or BrickLink?]({site}questions/buy-missing-parts/): one order list across sets, split by source
- [How should I store and label loose parts?]({site}questions/store-and-label-parts/): Storage and QR bin labels
- [Which sets can my loose parts build?]({site}questions/build-from-loose-parts/): Build Scout and Matchmaker
- [How do I keep my collection in one list?]({site}questions/track-your-collection/): sync with Rebrickable and Brickset, and imports

## Docs

- [Everything in one file]({site}llms-full.txt): this page's facts and the full text of the pages below, for one fetch
- [Bring your collection in from another app](docs/how-to/migrate.md): Brickset, Rebrickable, BrickLink and BrickTracker
- [Coming from another tool]({site}coming-from/): Rebrickable, Brickset, BrickLink, BrickTracker, Brickie or another app, with a preview before anything is added
- [Coming from Brickie]({site}coming-from/brickie/): Brickie was removed from the App Store; its sets are on Brickset, and Brick Work brings them over
- [Check a set's parts](docs/how-to/check-set-parts.md): Set Inspector
- [Pick parts for several sets](docs/how-to/pick-parts.md): Part Runner
- [Find sets your loose stock can finish](docs/how-to/match-stock-to-sets.md): Matchmaker
- [Back up and restore](docs/how-to/back-up-and-restore.md)
- [Upgrade Brick Work](docs/how-to/upgrade.md)
- [Settings reference](docs/reference/settings.md)
- [CLI reference](docs/reference/cli.md)

## API and MCP

- [API guide](docs/brickwork/api-v2.md): authentication, scopes, examples
- [OpenAPI contract](docs/brickwork/openapi-v2.yaml)
- [MCP server](docs/brickwork/mcp.md): tools, and how to connect an assistant
- [Connect an assistant](docs/how-to/connect-an-assistant.md)

## Optional

- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md)
- [Roadmap (milestones)](https://github.com/{repository}/milestones)
