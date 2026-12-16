<!-- site:skip -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="static/brickwork/lockup-horizontal-dark.png">
    <img src="static/brickwork/lockup-horizontal-light.png" alt="Brick Work" width="520">
  </picture>
</p>

<p align="center"><strong>Free, self-hosted workbench for your brick collection, synced with Rebrickable, Brickset and more.</strong></p>

<p align="center">
  <a href="https://github.com/Ulef1005/brick-work/releases/latest"><img src="https://img.shields.io/github/v/release/Ulef1005/brick-work?label=release" alt="Latest release"></a>
  <a href="https://github.com/Ulef1005/brick-work/releases/latest"><img src="https://img.shields.io/github/release-date/Ulef1005/brick-work?label=released" alt="Release date"></a>
  <a href="https://github.com/Ulef1005/brick-work/pkgs/container/brick-work"><img src="https://img.shields.io/badge/image-ghcr.io-blue" alt="Container image on GHCR"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Ulef1005/brick-work" alt="MIT licence"></a>
  <a href="https://github.com/Ulef1005/brick-work/actions/workflows/check.yml"><img src="https://github.com/Ulef1005/brick-work/actions/workflows/check.yml/badge.svg" alt="Checks"></a>
  <a href="https://glama.ai/mcp/servers/Ulef1005/brick-work"><img src="https://glama.ai/mcp/servers/Ulef1005/brick-work/badges/score.svg" alt="Ulef1005/brick-work MCP server"></a>
</p>

<p align="center">
  <a href="https://brick-work.app/demo/">Demo</a> ·
  <a href="#install">Install</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="https://github.com/Ulef1005/brick-work/milestones">Roadmap</a> ·
  <a href="https://brick-work.app/docs/">Docs</a> ·
  <a href="https://brick-work.app/">Website</a>
</p>

<p align="center"><sub>Listed on
  <a href="https://brickset.com/article/131478/app-directory">Brickset</a> ·
  <a href="https://selfh.st/weekly/2026-12-04/">Self-Host Weekly</a> ·
  <a href="https://www.brickdiscovery.com/tools/brick-work/">Brick Discovery</a> ·
  <a href="https://ca.unraid.net/apps/brick-work-1lgx2601p4cr10">Unraid Apps</a>
</sub></p>

## New in 1.3: your sets in 3D

<p align="center">
  <img src="docs/img/readme/6085-1-build-film.gif" alt="A 3D model of set 6085-1 builds itself step by step, then the castle turns pale and four missing parts stand out in colour" width="720">
</p>

<p align="center"><sub>Design prototype of the build film, sample data; the four missing parts are an example.<br>
Model: Stefan Frenz, <a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>, <a href="https://library.ldraw.org/media/omr_models/1619/6085-1.mpd">LDraw Official Model Repository</a>; parts: <a href="https://www.ldraw.org/">LDraw.org</a>; converted for Brick Work.</sub></p>

When a set has a model in the [LDraw Official Model Repository](https://library.ldraw.org/omr), Brick Work downloads it and shows it on the set page.

- **Your set in 3D:** a turning model on the set page, a full view with sections and a model you can pull apart, and a tap on a piece names the part ([View a set in 3D](https://brick-work.app/docs/how-to/view-a-set-in-3d/)).
- **Missing parts in the model:** switch on Missing and the pieces your copy lacks stand out in colour; damaged parts are marked, and a loose part can stand in for a missing one ([See missing parts in 3D](https://brick-work.app/docs/how-to/see-missing-parts-in-3d/)).
- **3D building instructions:** step by step, with the parts each step needs; see how far you get before a part runs out, find where a part goes, and check whether you can build a set you do not own ([Build step by step in 3D](https://brick-work.app/docs/how-to/build-step-by-step-in-3d/)).
- **Play build and pictures:** one button plays the set building itself; a share picture shows what is missing, and a set without a photo gets a picture rendered from its model.

For a set without a model, Brick Work links to the repository, where anyone can contribute one. The demo has two sets in 3D.

**Next on the roadmap:** build state per copy and custom sets, so a part is never counted twice and a MOC is a set like any other ([roadmap preview](https://brick-work.app/roadmap/), no dates).

<p align="center">
  <a href="https://brick-work.app/demo/">Demo</a> ·
  <a href="#install">Install</a> ·
  <a href="CHANGELOG.md">Changelog</a> ·
  <a href="https://github.com/Ulef1005/brick-work/milestones">Roadmap</a> ·
  <a href="https://brick-work.app/docs/">Docs</a> ·
  <a href="https://brick-work.app/">Website</a>
</p>

<p align="center"><sub>Listed on
  <a href="https://brickset.com/article/131478/app-directory">Brickset</a> ·
  <a href="https://selfh.st/weekly/2026-12-04/">Self-Host Weekly</a> ·
  <a href="https://www.brickdiscovery.com/tools/brick-work/">Brick Discovery</a> ·
  <a href="https://ca.unraid.net/apps/brick-work-1lgx2601p4cr10">Unraid Apps</a>
</sub></p>

## Roadmap preview: your sets in 3D

<p align="center">
  <img src="docs/img/readme/6085-1-build-film.gif" alt="A 3D model of set 6085-1 builds itself step by step, then the castle turns pale and four missing parts stand out in colour" width="720">
</p>

<p align="center"><sub>Preview: design prototype, sample data. Not rendered by the app yet; the four missing parts are invented.<br>
Model: Stefan Frenz, <a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>, <a href="https://library.ldraw.org/media/omr_models/1619/6085-1.mpd">LDraw Official Model Repository</a>; parts: <a href="https://www.ldraw.org/">LDraw.org</a>; converted for Brick Work.</sub></p>

An upcoming milestone brings 3D models of your sets into Brick Work, using community models from the [LDraw Official Model Repository](https://library.ldraw.org/omr). The foundations are in progress; none of the features below is in a release yet.

**Planned first**

- **Your set in 3D:** for most sets, the set page shows a live, turning model of your copy ([#1101](https://github.com/Ulef1005/brick-work/issues/1101)).
- **Missing parts in the model:** see where each missing part sits in the build ([#1102](https://github.com/Ulef1005/brick-work/issues/1102)).
- **3D building instructions:** step by step, with the parts each step needs and where they go ([#1104](https://github.com/Ulef1005/brick-work/issues/1104)).
- **A build film of your copy:** one button plays your copy building itself, with the missing parts standing out ([#1259](https://github.com/Ulef1005/brick-work/issues/1259)).

**Planned after:** build until you run out of parts, status by section, mark damaged parts, tap a part to find it, "can I build it?", a close part from your loose stock in place of a missing one, pictures for sets without a photo, your own MOC files, a share picture, 3D models in the demo, where does this part go, pull the model apart, a collection shelf. [All 3D issues](https://github.com/Ulef1005/brick-work/milestone/29).

3D models are there for sets that have a model in the LDraw repository. For a set without one, Brick Work will point you to LDraw, where you can contribute one.

<p align="center">
  <a href="https://brick-work.app/demo/">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/3e-part-desktop-1440-dark.png">
      <img src="docs/img/readme/3e-part-desktop-1440-light.png" alt="Brick Work: Set Inspector in the middle of a part check, the Motorized Excavator at part line 57 of 140 with Found and Missing buttons" width="620">
    </picture>
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/3c-picker-pick-phone-390-dark.png">
      <img src="docs/img/readme/3c-picker-pick-phone-390-light.png" alt="Brick Work: Part Runner on a phone, a fence lattice to pick for three sets" width="190">
    </picture>
  </a>
</p>

<p align="center"><sub>The screenshots show the demo's invented collection with real Rebrickable set and part pictures; a real install loads pictures from BrickLink and Rebrickable (no key needed).</sub></p>
<!-- /site:skip -->

# Brick Work

**Don't just manage your collection. Work with it.** Brick Work is a free, open-source (MIT) web app for your own computer or NAS. It helps you finish your sets, not only list them. Built with Claude Code; I review it and use it daily. I use it for my collection of about 200 sets.

**[Try the demo](https://brick-work.app/demo/)** (the real interface on an invented collection, nothing saved) or **[watch the tour](https://www.youtube.com/watch?v=R5Q_6GUB1OQ)** (1:36, recorded on v1.1).

## What it does, and why collectors like it

- **Set Inspector** goes through a set part by part: found, missing, later. *You know exactly what is missing, and you can stop and resume.*
- **Part Runner** fills several sets in one walk along your drawers. *One pass instead of one per set.*
- **Matchmaker** shows which incomplete sets your loose parts can finish. *You stop buying what you already own.*
- **Build Scout** ranks every set by how much your loose stock already makes. *"What can I build?" has an answer.*
- **Set detection** ranks the sets a bulk lot may hold, and a pull list takes you through them. *A bag of unknown bricks becomes sets.*
- **Part Spotter** names a piece from a photo (the photo goes to Brickognize, an outside service). *No more paging through catalogues.*
- **Order missing parts** combines the gaps of the sets you choose into one order list, with a BrickLink wanted list and a Pick a Brick file. *One order instead of many.*
- **Value and selling** shows what a copy cost and is worth, and drafts an asking price and listing text (nothing is posted). *You decide to keep, sell or part out with numbers.*
- **3D models** show a set with the missing parts of your copy in colour, and its building instructions step by step. *You see where the gaps are and how far you can build.*
- **Storage and labels** give every set, part and box a place, with printable QR labels that open a bin's contents on your phone. *You find things.*

It syncs your sets and wishlists with Rebrickable, Brickset and Brick Owl, brings in your BrickLink orders, prices and store lots, and imports files from Brickset, Rebrickable, BrickLink, Brick Owl and BrickTracker. It has a [REST API](https://brick-work.app/docs/developer/api-v2-reference/), a CLI and an [MCP server](https://brick-work.app/docs/brickwork/mcp/). Screens on [the workflows page](https://brick-work.app/workflows/) and in the [tutorials](https://brick-work.app/docs/tutorials/).

## In pictures

These screenshots show the built app on the demo's invented collection, with real Rebrickable set and part pictures.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/1c-sets-desktop-1440-dark.png">
    <img src="docs/img/readme/1c-sets-desktop-1440-light.png" alt="Brick Work: the sets list on an invented collection" width="620">
  </picture>
  <br><sub><strong>Your sets.</strong> The whole collection in one list, searchable and sorted the way you choose.</sub>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/readme-lot-detect-1024-dark.png">
    <img src="docs/img/readme/readme-lot-detect-1024-light.png" alt="Set detection on a bulk lot: the candidate sets with a score bar, here the Passenger Train at 100 % and the Motorized Excavator at 52 %, each with a Details button" width="620">
  </picture>
  <br><sub><strong>Set detection.</strong> The sets a pile of parts may have come from, ranked by score.</sub>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/readme-scout-set-1024-dark.png">
    <img src="docs/img/readme/readme-scout-set-1024-light.png" alt="Build Scout: sets ranked by how much of them your loose stock makes, with the selected Passenger Train, its missing parts and the Build it button" width="620">
  </picture>
  <br><sub><strong>Build Scout.</strong> Sets ranked by what your loose stock makes; <strong>Build it</strong> makes the copy in one undoable step.</sub>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/readme-order-missing-1024-dark.png">
    <img src="docs/img/readme/readme-order-missing-1024-light.png" alt="Order missing parts: four sets with gaps ticked on the left and the combined part lines on the right, each with its BrickLink price; Pick a Brick shows &quot;no element id&quot; here, as the demo parts carry none" width="620">
  </picture>
  <br><sub><strong>Order missing parts.</strong> The gaps of the sets you tick in one list; each line goes to BrickLink, and lines with an element id can go to Pick a Brick.</sub>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/img/readme/readme-sell-value-390-dark.png">
    <img src="docs/img/readme/readme-sell-value-390-light.png" alt="The Sell this copy card with an asking price built from the used sold average less the missing parts, and the Value card with Paid, Worth now and Gain" width="300">
  </picture>
  <br><sub><strong>Sell this copy and Value.</strong> An asking price worked out line by line, and the copy's gain since you bought it.</sub>
</p>

## I already use a collection tracker. Why Brick Work?

Keep it. Brick Work works with your collection wherever it lives, and it does the daily jobs a tracker leaves to you.

- **Your collection comes with you.** Keep owned and wanted sets in sync with Rebrickable, Brickset and Brick Owl, with a preview before every run and nothing deleted unless you tick it. Bring in BrickLink orders, prices and store lots, import Brickset, Rebrickable, BrickLink, Brick Owl and BrickTracker files, and take the gaps out again as BrickLink XML, the pick list as CSV and everything as Brick Work's own export file. The REST API and CLI cover the rest, and your data sits in one folder you own, so you are not locked in.
- **It helps with the jobs, not just the list.** Check a set, fill several sets in one walk along your drawers, see which sets your loose parts finish, order what is missing. A tracker tells you what you own; Brick Work helps you finish what you started.

## Why collectors stay

- **It is open to your own tools.** A versioned REST API with scoped tokens, an admin CLI and an MCP server, all on the same core. The MCP server has the API's scopes and Undo. Script your collection, or ask your assistant about it: read-only by default, writes only if you switch them on.
- **Your data stays yours.** Self-hosted in one folder you back up; no account, no telemetry.
- **Every change can be undone**, including changes from the API or an assistant.
- **Installable on a phone or desktop** from the browser, over HTTPS, no app store.

Not built for sealed-box investors, BrickLink store fulfilment or social profiles. It works next to BrickLink, Rebrickable, Brickset and Brick Owl, not instead of them, and is not affiliated with them or the LEGO Group.

## Listed on

- [Brickset app directory](https://brickset.com/article/131478/app-directory): apps that use the Brickset API
- [Self-Host Weekly](https://selfh.st/weekly/2026-12-04/) (selfh.st): New Software, 4 December 2026
- [Brick Discovery](https://www.brickdiscovery.com/tools/brick-work/): directory of tools for LEGO fans
- [Unraid Community Applications](https://ca.unraid.net/apps/brick-work-1lgx2601p4cr10): install from the Apps tab
- [AlternativeTo](https://alternativeto.net/software/brick-work/): software directory
- [Glama](https://glama.ai/mcp/servers/Ulef1005/brick-work): directory of MCP servers

A listing is not an endorsement.

## Where we stand

Release 1.3.0 (schema SCHEMA-AT-RELEASE). The schema is stable, upgrades are tested, and you install a published multi-arch image from GHCR with build provenance and an SBOM. What comes next is in the [GitHub milestones](https://github.com/Ulef1005/brick-work/milestones), with no dates. Self-hosted and single-user: for a home network or a VPN, not the open internet.

## Install

Pick your platform, none of these needs Git:

- **Unraid:** find **Brick Work** in Community Applications. [Unraid guide](docs/how-to/install-unraid.md).
- **Synology, other NAS and Portainer:** paste one compose file. [NAS and Portainer guide](docs/how-to/install-nas.md).
- **Windows or a Mac:** [install with Docker Desktop](docs/how-to/install-docker-desktop.md), about 15 minutes.

With Git and Docker Compose:

```sh
git clone --branch v1.2.2 https://github.com/Ulef1005/brick-work.git
cd brick-work
mkdir -p data
sudo chown 1000:1000 data    # the container runs as uid 1000
cp .env.sample data/.env     # set BW_AUTHENTICATION_PASSWORD (or BW_ALLOW_NO_LOGIN=1 on a single trusted computer)
docker compose pull && docker compose up -d
```

Open `http://localhost:3333`, sign in, press **Download the catalogue** (no key needed), add a set and check its parts. NAS notes, keys, settings, upgrading, backup, the API and MCP are in the [documentation](https://brick-work.app/docs/).

## More

[Documentation](https://brick-work.app/docs/) · [CHANGELOG](CHANGELOG.md) · [For AI assistants](https://brick-work.app/llms.txt) · [Contributing, security and conduct](#contributing-security-and-conduct) · [Repository](#repository) · [Licence and trademarks](#licence-and-trademarks) · [Acknowledgements](#acknowledgements)

## Documentation

The documentation site (published on GitHub Pages) shows this README, the API reference rendered from [openapi-v2.yaml](docs/brickwork/openapi-v2.yaml), and the [MCP guide](docs/brickwork/mcp.md). The [API guide](docs/brickwork/api-v2.md) covers authentication, conventions and examples. Build the site locally with `python scripts/build_site.py _site`.

`SITE_BASE` sets the deployment path, with a leading and trailing slash. It defaults to `/<repo-name>/` (from `GITHUB_REPOSITORY`, or `Ulef1005/brick-work`) for GitHub Pages; use `SITE_BASE=/ python scripts/build_site.py _site` for `brick-work.app` at the domain root. The site, demo assets and documentation canonical URLs share this setting.

The docs are held to the code by the test suite: the API reference is the contract the routes are checked against, the MCP tool lists are generated from the server, and `tests/test_docs_drift.py` fails when a setting, a `brickwork` command or a link in the docs does not match the code.

## For AI assistants

If you are an AI assistant answering a question about Brick Work, [llms.txt](https://brick-work.app/llms.txt) has the facts in one short file, with links to the docs as plain Markdown. In brief:

- Free and open source (MIT), self-hosted, single user; no account and no telemetry. Not affiliated with the LEGO Group.
- For private collectors who rebuild, sort and finish sets; not for sealed-box investors or BrickLink stores.
- Runs in Docker (Docker Desktop on Windows or a Mac): image `ghcr.io/ulef1005/brick-work`, amd64 and arm64, then `http://localhost:3333`.
- Everything lives in one folder, `data/`. The catalogue comes from Rebrickable's public download and needs no key.
- Owned and wanted sets sync both ways with Rebrickable, Brickset and Brick Owl. BrickLink has no API for a collection or wanted lists, so Brick Work brings in its orders, prices, store lots and files. Imports files from Brickset, Rebrickable, BrickLink, Brick Owl and BrickTracker.
- A REST API at `/api/v2` with an OpenAPI contract, the `brickwork` CLI and an MCP server (`brickwork mcp`); its write tools are off unless enabled.
- To try it without installing anything: the [demo](https://brick-work.app/demo/).

## Contributing, security and conduct

Bug reports and feature requests are welcome as GitHub issues; see [CONTRIBUTING](CONTRIBUTING.md). Report security problems privately as described in [SECURITY](SECURITY.md). Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## Repository

This GitHub repository is the canonical source: changes land here first. The maintainer keeps a read-only pull mirror of it for backups; nothing is pushed into this repository from anywhere else. The project's history before the first public release is not published.

## Licence and trademarks

MIT; see [LICENSE](LICENSE), which keeps the upstream copyright notice, and [THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES.md) for fonts and icons. The folders [`not-mit/`](not-mit/NOTICE.md), [`docs/img/tutorials/`](docs/img/tutorials/NOTICE.md) and [`docs/img/readme/`](docs/img/readme/NOTICE.md) are the exception: Rebrickable and LEGO pictures and data for the demo, and screenshots of them, not under the MIT licence, not part of the app or the image.

LEGO® is a trademark of the LEGO Group of companies, which does not sponsor, authorize or endorse this project. Brick Work bundles no catalogue data or images from BrickLink or Brickset, and from Rebrickable only what is in `not-mit/`; each install downloads Rebrickable's public files itself and uses its owner's keys for the rest.

## Acknowledgements

Brick Work was inspired by [BrickTracker](https://gitea.baerentsen.space/FrederikBaerentsen/BrickTracker), by Frederik Baerentsen and contributors. The upstream MIT notice is preserved in [LICENSE](LICENSE).
