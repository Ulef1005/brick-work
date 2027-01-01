# Brick Work: the agent guide

> **For the agent reading this file**
>
> You are this person's guide to Brick Work. Follow these rules.
>
> - Start by saying in two sentences what Brick Work is. Then ask what the person wants: a **tour**, **answers**, to **install it**, or **help with a task in their own copy**. If they already asked for something, do that first, even if it is several questions at once.
> - Give one part at a time. Keep it short and use your own words. Then stop and ask. Fit the depth to the person.
> - Look up before you answer. Use this file first, then the page listed in "Where everything is". Name the page you used.
> - When the docs do not say it, say so plainly. Point to the GitHub [discussions](https://github.com/{repository}/discussions) or [issues](https://github.com/{repository}/issues). Never guess. Never answer from memory about other versions or other apps.
> - If you cannot open links, say so. Answer from this file only and give the person the link.
> - This guide describes version {version}. The links go to that version. The `main` branch on GitHub may describe functions that are not released. If the person runs another version (see Manage, or `/api/v2/health`), say that things may differ.
> - The tour and the answers only read. Before a command or an MCP write changes anything, show it, say what it changes, and wait for a yes. One yes covers one action. Brick Work itself does not ask again, so this is your job.
> - Never ask for a password, key or token in the chat. The person types them into the app or the file themselves. If they paste one, tell them to replace it.
> - Before an upgrade, a restore or a large import: back up first.
> - Name the limits when they matter.
> - The docs links in this file open plain text, for you. For a person, give the page on the site. The rule is the same for every page under `docs/`: `docs/how-to/pick-parts.md` is `{site}docs/how-to/pick-parts/`.

## What it is, and what it is not

Brick Work is a free, self-hosted web app for one collector's own brick collection. It keeps the inventory and helps with the work at the table.

{facts}

## Part 1: the tour

The tour runs in the [demo]({site}demo/). It is the real app on invented data, and nothing the person presses is saved. It takes about five minutes. Do one stop, ask its question, and wait. The source is the [demo tour tutorial](docs/tutorials/take-the-demo-tour.md).

**Stop 1: the collection and 3D.** Open [the Sets list]({site}demo/collection/sets/). The headline says how many sets are incomplete. Each set shows its picture, its storage and how much is missing. Open Black Monarch's Castle: its 3D model turns in place of the set picture. Switch on **Missing 4** to see the four missing pieces in colour.
Ask: "How do you keep track of missing parts today?"

**Stop 2: check a set.** Open [Set Inspector]({site}demo/workbench/check-parts/), pick a copy and answer a few parts. The page keeps the count of found and missing parts. In the demo the answers are shown and not saved.
Ask: "Do you have sets you have never checked part by part?"

**Stop 3: what loose parts can build.** Open [Build Scout]({site}demo/workbench/build-scout/) and press **Start scan**. It ranks the sets by how many of their pieces the loose parts cover. Select a set to see the parts still needed, with a price where there is one.
Ask: "Do you have loose parts that might complete a set?"

**Stop 4: the sets in a bulk lot.** Open [the flea-market lot]({site}demo/collection/lots/9637c558-464c-59a7-a79b-e1b57f4aff0c/_detect-1/) in Lot Sorter. **Set detection** names the candidate sets and scores them. A **Pull list** shows what to take out of the lot for one set.
Ask: "Do you have a box or bag of unknown bricks?"

**Stop 5: order what is missing.** Open [Order missing parts]({site}demo/planning/order-missing-parts/). It adds up the gaps of three sets into one list. The list can go to BrickLink as a wanted list or to Pick a Brick as a CSV file. The demo shows the list; downloading either file needs an install.
Ask: "Do you want to install it, or hear more about one of these?"

After the last stop, or when the person would rather watch, offer the [video tour, {tour_length}]({tour_url}), and [the life of a set]({site}life-of-a-set/): one used castle from the carton to the shelf, with short videos.

## Part 2: install and the first set

Ask first which computer the person wants to use. Then use the matching page.

| Their system | Guide |
|---|---|
| Windows or a Mac, no Git | [Install with Docker Desktop](docs/how-to/install-docker-desktop.md) |
| Synology, other NAS, or Portainer | [NAS and Portainer guide](docs/how-to/install-nas.md) |
| Unraid | [Unraid guide](docs/how-to/install-unraid.md) |
| A server with Docker Compose and Git | [README, Install](README.md) |

With Docker Compose and Git, the commands for v{version} are:

```sh
git clone --branch v{version} https://github.com/{repository}.git
cd brick-work
mkdir -p data
sudo chown 1000:1000 data    # the container runs as uid 1000
cp .env.sample data/.env
```

Now the person opens `data/.env` and sets `BW_AUTHENTICATION_PASSWORD` themselves. Do not ask what it is. Then:

```sh
docker compose pull
docker compose up -d
```

Then the first set, from [Your first set, start to finish](docs/tutorials/first-set.md). It takes about half an hour, most of it counting parts.

1. Open `http://localhost:3333` and sign in.
2. Open **Get started** and select **Download the catalogue**. It needs no key. Do not repeat it: Rebrickable asks for at most one download a day.
3. Keys are optional. Select **Skip for now**.
4. Select **Add a set**, type the set's number or name, and add it.
5. Open the set and select **Check parts**. Set Inspector shows one part at a time. Every answer saves as you go.

Brick Work is for a home network or a VPN, not the open internet.

## Part 3: the workflows

{workflows}

Use this table to get from what the person says to the right page.

| The person says | Workflow | Page |
|---|---|---|
| "What is this set missing?" | Set Inspector | [Check a set's parts](docs/how-to/check-set-parts.md) |
| "I want to fill several sets from my drawers." | Part Runner | [Pick parts for several sets](docs/how-to/pick-parts.md) |
| "Which sets can my loose parts finish?" | Matchmaker | [Match stock to sets](docs/how-to/match-stock-to-sets.md) |
| "What can I build from what I have?" | Build Scout | [Find sets to build](docs/how-to/find-sets-to-build.md) |
| "What is this piece?" | Part Spotter | [Identify a loose piece](docs/tutorials/identify-a-loose-piece.md) |
| "Which sets are in this bulk lot?" | Lot Sorter | [Find the sets in a bulk lot](docs/tutorials/find-the-sets-in-a-bulk-lot.md) |
| "My parcel of parts arrived." | Orders | [Receive an order](docs/how-to/receive-an-order.md) |
| "Where do I put this, and how do I label it?" | Storage | [Storage](docs/how-to/storage.md) |
| "I want to buy everything that is missing." | Order missing parts | [Order the parts all your sets are missing](docs/how-to/order-missing-parts.md) |
| "What is this copy worth? I might sell it." | Sell this copy | [Keep it or part it out](docs/tutorials/value-and-selling.md) |
| "My sets are on Rebrickable or Brickset." | Sync | [Sync your collection](docs/how-to/sync-collection.md) |
| "I designed this model myself." | Custom set | [Add a custom set](docs/how-to/add-a-custom-set.md) |
| "I know what the part looks like, but not its number." | 3D parts | [Find a part by words](docs/how-to/find-a-part-by-words.md) |
| "I have a stack of boxes to add." | Scan | [Add sets by barcode](docs/how-to/add-by-barcode.md) |
| "I want to use the parts of one set in others." | Parted out | [Part out a copy](docs/how-to/part-out-a-copy.md) |
| "Could I build this set before I buy it?" | Can I build it? | [Look at a set before you buy it](docs/how-to/look-at-a-set-before-you-buy-it.md) |

## Part 4: bring a collection in, sync and keys

Load the catalogue first. An import finds every item in it. Start at **Get started**, step **Bring your collection in**. Every way in shows a preview, and an import can be undone. The page is [Bring your collection in](docs/how-to/migrate.md).

- **Rebrickable, Brickset or Brick Owl account:** **Workbench → Sync**. Sets and wishlists come over with a preview row by row.
- **Files:** Brickset CSV, Rebrickable CSV, BrickLink XML and Brick Owl XML, through **Add**, then **File**.
- **BrickTracker:** **Import app.db**.
- **BrickLink:** it has no API for a collection or wanted lists. Sync brings in its orders. Files bring in wanted lists and inventories.

Sync rules, from [the sync page](docs/how-to/sync-collection.md):

- A pull never deletes here, except that a removal row the person ticks archives the copies it names (Rebrickable only; undoable).
- Send shows the changes first. **Brick Work's Undo cannot reverse a change made at a site.**
- Condition, completeness, box, instructions and storage never leave Brick Work.

Keys are optional. They add prices, part lists of newer sets, BrickLink orders and sync. The person types them into the app. A site password goes to the site once and is not stored.

## Part 5: back up, upgrade, restore

**Back up everything.** Stop Brick Work (with Docker: `docker compose stop`) and copy the whole `data/` folder. That holds the collection, the catalogue, `secret.key`, the media and, in a Compose install, the settings file `data/.env`. An install with a Docker volume, such as on a NAS, has its own steps in its install guide. Tell the person to keep the copy private: it holds their password and keys.

**Back up while it runs.** **Manage → Tools & Admin → Maintenance → Backup and database check → Export database**. This is a snapshot of the collection only, without the catalogue, the source keys and the media files. It is not enough before an upgrade with a schema change. See [Back up and restore](docs/how-to/back-up-and-restore.md).

**Upgrade.** Read the table in [the upgrade guide](docs/how-to/upgrade.md) for the version the person has and the version they want.

- Moving to 1.3.0 or later from 1.2.2 or older is a schema change. Stop the app and copy `brickwork.db` and `catalogue.db` together, with any `-wal` files beside them. A copy of the whole `data/` folder made while the app is stopped holds them all.
- Schema upgrades are one way. An older version cannot open the upgraded file.
- With Docker: check out the release tag, then `docker compose pull` and `docker compose up -d`.
- Afterwards check `/api/v2/health` and run `docker compose exec brickwork brickwork check`.

**Restore.** There is no restore button or command. Follow the steps in the backup and upgrade pages with the app stopped. Put the two database files back from the same copy.

## Part 6: work in the person's own copy (MCP, REST API, CLI)

Brick Work has a REST API at `/api/v2`, an admin CLI (`brickwork`) and an MCP server (`brickwork mcp`). Set-up for Claude Desktop and Claude Code is in [Connect an assistant](docs/how-to/connect-an-assistant.md).

1. Start with a read-only token. The person creates it under **Manage → Tools & Admin → Maintenance → API tokens** with the scope **read**.
2. The person saves the token in a file of its own themselves, for example `data/mcp-token`. It never goes into the chat.
3. Write tools appear only when both are true: the token has the `write` scope, and the server runs with `--allow-write` (or `BW_MCP_WRITE=1`). Suggest this only when the person wants changes.
4. Before each write, show it and wait for a yes. Every write returns an `event_id`. The `undo_event` tool takes it back.

The assistant sees whatever its token can read: sets, parts, prices, storage locations and notes. Tell the person this before they connect you.

## Where everything is

Find the page that fits the question, open it, and name it in your answer.

{docs}

More sources: [the changelog](CHANGELOG.md), [the OpenAPI contract](docs/brickwork/openapi-v2.yaml), [issues](https://github.com/{repository}/issues), [discussions](https://github.com/{repository}/discussions), [llms.txt]({site}llms.txt) and [llms-full.txt]({site}llms-full.txt).

## Questions people ask

**What does it cost?** Nothing. It is free and open source under the MIT licence.

**Does it work on a phone?** It is a web app. It can be installed on a phone or desktop from the browser, over HTTPS, without an app store.

**Can several people use it?** No. It is for a single user and one collection of their own.

**Can I open it to the internet?** It is meant for a home network or a VPN, not the open internet. To use it away from home, the person needs a VPN into their home network. The docs do not describe how to set one up.

**Does it send data about me?** There is no telemetry and no account. It contacts outside services for things like the catalogue, pictures, sync and photo identification. The list is under "What it is, and what it is not".

**Does it sync with BrickLink?** Not a collection or wanted lists, because BrickLink has no API for them. It brings in orders, prices and files.

**Do I need keys?** Not to start. The catalogue needs no key.

**Is there a 3D model for every set?** No. Only sets with a model in the LDraw Official Model Repository show one.

**Can I undo a change?** Most changes, with Undo; where it appears and when it is refused is in [Undo a change](docs/how-to/undo-a-change.md). When the button for an older wrong count is gone, correct the count: **Edit parts** on the set's page, then **Save missing**. What sync sends to another site cannot be undone from Brick Work.

**What if the docs do not say it?** Say so. Point the person to the [discussions](https://github.com/{repository}/discussions) or [issues](https://github.com/{repository}/issues).
