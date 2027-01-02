---
audience: developer
verified: 1.0
---

# Command line

*Since 0.5.0.*

`brickwork` is the administrator command line. It reads the same [settings](settings.md) as the app, so it works on the database named by `BW_DB_PATH`. In a Docker install, run it inside the container:

```text
docker compose exec brickwork brickwork <command> ...
```

> **On `main` (the 4.0 development line):** `setup` creates a 4.0 collection and says where `catalogue.db` goes, and `mcp` talks API v2 (`/api/v2`). `migrate` (the BrickTracker-era importer) is gone (a 3.3 collection moves with `migrate4`), and `sync` and `import-bricktracker` run on the 4.0 store. The catalogue itself is built with `python -m brickwork.store4` (see [catalogue](#catalogue)). This page otherwise describes release 0.5.

Every command takes `--json` to print its result as JSON instead of plain lines, and `-h` for its usage. A command that fails prints the reason on standard error and exits with status 1. With `BW_READ_ONLY` on, the `token` and `wishlist` commands that change something are refused.

## setup

*Since 0.5.0.*

Creates the database at `BW_DB_PATH` (and its folder) if it does not exist yet. It is created with the freshness rules a new collection starts with (prices 30 days, metadata 365 days, pictures never). It also gets the three statuses Brick Work itself reads, *Set is checked*, *Box present*, and *Instructions present*, which cannot be renamed or archived. Run it once before the first start. Running it again changes nothing, and a database set up by an older version is refused with the fix named.

```text
brickwork setup
brickwork setup --if-missing
```

*Since 1.0.1:* `--if-missing` uses the app's collection path rules, including `BW_DB_PATH` from the environment or `data/.env`. If that path exists in any format, it succeeds with `setup: skipped` and `reason: collection exists` without opening or changing the file. If missing, it creates and seeds the collection as plain `setup` does, without downloading the catalogue. The container entrypoint runs this automatically before starting the server; a setup failure stops the container.

## check

*Since 0.5.0.*

Checks the database: the SQLite integrity and foreign keys of the collection, the SQLite integrity of the catalogue file beside it, and the row count of every table. It then checks that the two files belong together (*since 0.6.0*), one named check each:

- `binding`: the collection is bound to this catalogue and every build it activated is in the catalogue file.
- `born_keys`: every catalogue item and colour in the collection has the same id and born key in the catalogue.
- `inventory_keys`: every part list the collection names (a set or figure and a version) exists in the catalogue.
- `digests`: projected items agree with the catalogue row they came from (once the collection is reconciled), and the part lists the collection names agree with their own lines.

A failed check prints what is wrong and the fix (restore the pair from one archive, or `catalogue rebuild`, or reconcile). A copy whose part list changed in the catalogue is counted, not a failure. Opens the files read-only. Exits with status 1 when a check finds a problem. The **Database** page (**Tools & Admin → Maintenance → Backup and database check**) runs the same check and keeps its result; this command does not.

```text
brickwork check
```

## worker

*Since 0.5.0.*

Works through the queued imports once (up to 100 jobs) and exits. Use it with `BW_EMBEDDED_WORKER=0` on a headless install, run periodically, for example from cron.

```text
brickwork worker
```

## token

*Since 0.5.0.*

Creates, lists, and revokes API tokens. A new token's secret is printed once; only its hash is stored.

```text
brickwork token create --name NAME [--scope SCOPES] [--expires DAYSd]
brickwork token list
brickwork token revoke ID
```

| Argument | Command | Meaning |
|---|---|---|
| `--name NAME` | `create` | Required. A unique name, 1 to 80 characters; `bootstrap` is reserved. |
| `--scope SCOPES` | `create` | Comma-separated: `read`, `write`, `admin`. Default `read`. |
| `--expires DAYSd` | `create` | Lifetime in days, such as `90d`. Default: no expiry. |
| `ID` | `revoke` | The token id from `token list`. |

## mcp

*Since 0.5.0.*

Runs the MCP server for an assistant. By default it speaks MCP over standard input and output and calls the app's API. Read tools only, unless writes are allowed and the token has the scope for them.

```text
brickwork mcp [--transport stdio|http] [--in-process] [--api-url URL]
              [--token-file FILE] [--allow-write] [--host HOST] [--port PORT]
```

| Argument | Default | Meaning |
|---|---|---|
| `--transport` | `stdio` | `stdio` for a local assistant; `http` serves Streamable HTTP at `/mcp`. The HTTP server refuses to start without a login password, as the app does. |
| `--in-process` | off | Use the local database directly through an in-process API instead of calling a running app. |
| `--api-url URL` | `http://127.0.0.1:3333/api/v2` | The API to call when not in-process (a default install). The URL ends in `/api/v2`; an address that answers with the web app instead says so. |
| `--token-file FILE` | `BW_API_TOKEN` | A file holding the API token. Without it, the `BW_API_TOKEN` setting is used. |
| `--allow-write` | off | Turns on write tools, as `BW_MCP_WRITE=1` does. |
| `--host HOST` | `127.0.0.1` | Listen address for `--transport http`. |
| `--port PORT` | `5000` | Listen port for `--transport http`. |

## wishlist

*Since 0.5.0.*

Manages named wishlists and their wishes. A list is named by its id or its exact name. Run `brickwork setup` first.

```text
brickwork wishlist list [--archived]
brickwork wishlist create NAME
brickwork wishlist rename LIST NAME
brickwork wishlist archive LIST
brickwork wishlist restore LIST
brickwork wishlist move LIST WISH_ID [WISH_ID ...]
brickwork wishlist copy LIST WISH_ID [WISH_ID ...]
brickwork wishlist export LIST --format bricklink|rebrickable [--kind sets|parts]
brickwork wishlist undo EVENT_ID
```

| Argument | Command | Meaning |
|---|---|---|
| `--archived` | `list` | Include archived lists. |
| `NAME` | `create`, `rename` | The list's (new) name. |
| `LIST` | all but `list`, `create`, `undo` | A wishlist id or exact name. For `move` and `copy` it is the target list. For `export`, `all` exports every list. |
| `WISH_ID` | `move`, `copy` | Wish ids (the long hexadecimal ids) to move or copy, up to 500. |
| `--format` | `export` | Required. `bricklink` (Wanted List XML) or `rebrickable` (CSV). |
| `--kind` | `export` | `sets` or `parts`. Default `parts`. |
| `EVENT_ID` | `undo` | The event id a wishlist change printed. |

`export` prints the file to standard output and a summary (exported and omitted lines) to standard error.

## custom-set

Creates and changes custom sets.

```text
brickwork custom-set add NAME [--number N] [--own] [--designer DESIGNER] [--link LINK] [--licence LICENCE]
                         [--condition new|used] [--note NOTE] [--parts FILE]
                         [--photo FILE] [--instructions FILE]
brickwork custom-set change NUMBER [--name NAME] [--number N] [--designer DESIGNER] [--link LINK] [--licence LICENCE]
brickwork custom-set undo EVENT_ID
```

| Argument | Command | Meaning |
|---|---|---|
| `NAME` | `add` | The set's name. `add` creates a custom set with its first copy. |
| `--number N` | `add` | The number of the design. Needed without `--own`. |
| `--own` | `add` | Your own design: without `--number` it gets the next `BW-` number. |
| `NUMBER` | `change` | The number the set has now. |
| `--name`, `--number` | `change` | The new name or number. |
| `--designer`, `--link`, `--licence` | `add`, `change` | The designer, link, and licence. With `change`, `''` clears the value. |
| `--condition` | `add` | `new` or `used`. |
| `--note` | `add` | A note. |
| `--parts FILE` | `add` | A parts list: BrickLink XML, Rebrickable CSV, `.ldr`, `.mpd` or `.io`. Lines that need your confirmation stay open and are not on the copy. The command prints how many lines matched. It also prints how many you must confirm, and how many were not matched. |
| `--photo FILE` | `add` | A photo of the set, up to 15 MB. |
| `--instructions FILE` | `add` | A PDF of its building instructions, up to 20 MB. |
| `EVENT_ID` | `undo` | The event id of a custom set change. |

## trivia

*Since 1.5.0.*

Takes in, replaces and removes your researched facts about sets ([Add your own researched facts](../how-to/browse-your-sets.md#add-your-own-researched-facts)). Run `brickwork setup` first.

```text
brickwork trivia import FILE
brickwork trivia replace FILE
brickwork trivia remove
```

| Argument | Command | Meaning |
|---|---|---|
| `FILE` | `import` | A file of facts. It is refused when there are facts already. |
| `FILE` | `replace` | A file of facts that takes the place of the facts there are, if any. |

The file is UTF-8 text with one JSON object on each line. Blank lines are skipped. It holds at most 5000 facts and is at most 2 MB.

| Key | Meaning |
|---|---|
| `set` | Required. The set number with its version, as in `1234-1`, at most 40 characters. |
| `text` | Required. The fact, at most 500 characters. |
| `source` | Required. An `https://` address with a host name, at most 2000 characters. The host name must end in a name such as `.org`, not in a number. It has no user name, no IP address, no space, and no backslash. |
| `date` | Required. A real date as `YYYY-MM-DD`. |
| `confidence` | Optional. A text of at most 40 characters, or a number. |

No value holds control or invisible characters. Other keys and a repeated key are refused. The same text twice is refused only under the same set number. Under two numbers of one set, the page shows it once.

A refused file changes nothing. The message names the first bad line and the reason, and does not repeat the line.

`import` and `replace` print the number of facts and of sets. `unknown_sets` holds the set numbers that Brick Work does not know, neither from the catalogue nor from your collection. Without a catalogue, it holds every set that is not in your collection. A custom set's number counts as unknown, because facts are only for sets with a number at Rebrickable or BrickLink. `ambiguous` names the set numbers that fit several sets, each with its lines in the file, for example two sets that share a BrickLink number. No page shows these facts. All of these facts are kept in the file. A fact under the number of a set you merged into another shows on the set that stays. `remove` prints `removed`, which is false when there was no file. The app shows a change at the next page load. A read-only instance refuses all three commands. Only one of the three commands runs at a time. A second one waits up to 5 seconds, then ends with a message and changes nothing.

## export

Writes the owned collection to standard output as a file other tools open. Run `brickwork setup` first. It reads only, so it works on a read-only instance.

```text
brickwork export KIND [--format csv|bricklink|rebrickable] [--id ID ...]
```

| Argument | Meaning |
|---|---|
| `KIND` | `set`, `part` or `minifigure`. |
| `--format` | `csv` (Brick Work's own columns, the default), `bricklink` (wanted-list XML) or `rebrickable` (CSV). |
| `--id` | Export only this copy or stock row id. Repeat it for more, up to 200 different ids. |

The BrickLink file adds up rows of the same item, colour and condition; the Rebrickable file rows of the same item and colour. A row with no number on the target site is left out. A summary (`exported`, `skipped`) goes to standard error. The same files come from `GET /export/collection.csv`, `/export/collection.xml` and `/export/collection.rebrickable.csv`.

## export-all

Writes Brick Work's own export file: a zip with a manifest and one JSON Lines file per table. Run `brickwork setup` first. It reads only, so it works on a read-only instance.

```text
brickwork export-all --output FILE [--sections places,flags,collection,wishes,views]
```

| Argument | Meaning |
|---|---|
| `--output` | Required. The zip file to write. |
| `--sections` | Comma-separated sections. All four when absent, plus `views` when there is a saved view. |

The file holds places and storage, flags, lots, copies with their part-line marks, loose stock, and wishlists with their wishes. Items and colours are named by provider and number, not by this install's ids. With the `collection` section, it also holds live custom sets with every version of their parts lists, in `data/custom_set.jsonl`. Their photo, PDF and 3D model files are not in it. Orders, part checks, market prices, photos, secrets and history are not in it. The prices you paid and the values you recorded are. A summary of row counts goes to standard error. The same file comes from `GET /export/brickwork.zip`. The export is refused, and no file is written, when a value in it (a name, for example) holds a secret Brick Work knows of. The source keys stored in Brick Work count too. A secret in a note is masked instead (#836, #842).

## move

*Since 1.5.0.*

Writes, checks and takes in a move file: one zip with the database and its catalogue. Use it to move Brick Work to another machine ([Restore or move with a move file](../how-to/back-up-and-restore.md#restore-or-move-with-a-move-file)).

```text
brickwork move export [--output FILE] [--json]
brickwork move check FILE [--json]
brickwork move take-in [--json]
```

### move export

Writes `brickwork.db` and its `catalogue.db` into one zip, a pair that belongs together, while Brick Work runs. Without a catalogue file, the zip holds the database only. It works on a read-only instance.

Without `--output`, the file is `brickwork-move-<time>.zip` in the current folder. With Docker, give `--output` a path under `/app/data`, so that the file is on the host. The `--output` file must not exist. Only its owner can read the new file.

These are never in the file:

- API tokens.
- Stored source keys. The database is rewritten, so they are not in freed pages either.
- The files `secret.key`, `session.key`, `sign-in.json` and `.env`.
- The media files.
- The researched facts in `trivia/facts.jsonl`.

It writes nothing and exits with status 1 in these cases:

- A key or token that Brick Work knows is still in the data, for example typed into a note or a name. Remove it and try again.
- There is too little free space. It needs about twice the size of the two databases, plus a reserve, in the folder of the new file.
- The `--output` file exists already.
- The database is damaged, or the catalogue does not belong to it.
- The file would be larger than `move check` accepts (8 GiB for the file, 16 GiB for each database).

### move check

Checks a move file or a bare `brickwork.db`. It needs no collection. It changes nothing: it works on private copies and removes them again.

It checks these things:

- The zip holds `brickwork.db`, and at most `catalogue.db` beside it. Nothing else.
- The databases are not damaged.
- The database has the layout of its schema version. A file from a newer Brick Work is refused.
- The catalogue is a Brick Work catalogue and belongs to the database.
- There is enough free space to unpack the file.

A disk that is full or cannot be written is reported as such, and the file is not judged.

It prints the schema version, whether there is a catalogue, the sizes, some counts, and any warnings. References to rows that are not there are a warning, not a refusal. A bare database has no catalogue, so the catalogue must be built again after it is taken in. A bare database with a filled `-wal` or `-journal` file beside it is refused.

The limits are 8 GiB for the file you check and 16 GiB for each database inside a zip.

The exit status is 0 when the file passed, or 1 when it is refused.

### move take-in

Takes in the one `.zip` or `.db` file in the folder `restore/` beside the database. It also finishes or undoes a move that was stopped. The container entrypoint runs it before the server starts. When the app starts without that script, it does this itself. Stop Brick Work before you run it by hand. While something else uses the database, nothing is taken in.

The exit status is 0 also when the file was refused or the database is in use. It is 1 only when a stopped move can be neither finished nor undone, and on a read-only instance with a stopped move; nothing is changed then. A read-only instance takes nothing in.

## import-file

Shows what importing a Brick Work export file would do, and with `--apply` adds what is new. Run `brickwork setup` first.

```text
brickwork import-file FILE [--sections places,flags,collection,wishes,views] [--apply]
```

| Argument | Meaning |
|---|---|
| `FILE` | A file made by `brickwork export-all`. |
| `--sections` | Only these sections of the file. |
| `--apply` | Add the rows that are new, as one event. Without it nothing is written. |

For each table the command counts the rows that are new, already here, different here, or that it cannot place because an item, a colour or a parent is missing. A row that differs is listed with the fields that differ and is never overwritten. Custom sets are counted as a table of their own (`custom_set`, with `lines_unmatched`), and the result of `--apply` has `custom_sets` and `list_lines_unmatched`. A custom set is found by its number, upper and lower case alike; other details or versions under that number are a difference. The command refuses a file that is not an export, is too large or comes from a newer Brick Work.

With `--apply` the new rows are added in one step, each marked as added from a file. A row already here or different here is left alone. Importing the same file twice adds nothing the second time. Undo the event with `POST /events/ID/undo` or on the Events page; it is refused if a row the import made was changed since.

## migrate4

*Since 0.6.0.*

Builds a new 4.0 collection file from a 3.3 one. It is the command `python -m brickwork.store4 migrate`, under the name the design gives it. The 3.3 file is opened read-only and never changed; the new file is published only when the independent proof passes. Run it on a copy first.

```text
brickwork migrate4 --in OLD_DB --catalogue CATALOGUE_DB --mappings MAPPINGS_DIR
                   --out NEW_DB --report REPORT_DIR [--pin PROOF]
```

| Argument | Meaning |
|---|---|
| `--in` | Required. The 3.3 `brickwork.db`. |
| `--catalogue` | Required. The `catalogue.db` the new ids are minted against. |
| `--mappings` | Required. The folder of mapping files that catalogue was built with. |
| `--out` | Required. The new file. It must not exist. |
| `--report` | Required. A new or empty folder for the proof and the report. |
| `--pin` | Optional. The `proof.json` or `summary.md` of an earlier run: refuse unless the catalogue and the mapping files are identical to that run's. |

The exit status is:

- 0 when the proof passed and the file was published
- 10 when the proof failed
- 11 when the command refused before writing, also when [a move](#move-take-in) was stopped half way in the folder of `--out` or of `--catalogue`, or of the configured database (`BW_DB_PATH`)
- 12 when 3.3 rows need a decision

## import-bricktracker

*Since 0.5.0; on the 4.0 store since 4.0.*

Imports a BrickTracker collection into the current database in two steps: make a plan, then apply it. BrickTracker stores Rebrickable numbers, so every set, part, figure and colour the catalogue knows is placed exactly; the rest is listed in the plan as not placed. One import is one event that **Undo** takes back ([Import from BrickTracker](../how-to/import-from-bricktracker.md)).

```text
brickwork import-bricktracker APP_DB [--plan-only] [--decisions DECISIONS_JSON]
brickwork import-bricktracker --apply PLAN_ID [--decisions DECISIONS_JSON]
```

| Argument | Meaning |
|---|---|
| `APP_DB` | The BrickTracker `app.db` of any version, opened read-only. Give either this or `--apply`. |
| `--plan-only` | Make the plan and stop; it prints the plan id, the summary and what is not placed. |
| `--apply PLAN_ID` | Apply a stored plan. A plan applies once. |
| `--decisions` | A JSON file mapping row keys (`copy:ID`, `stock:ID`, `lot:ID`, `wish:N:SET`) to `add` or `skip`. |

## catalogue

*Since 0.5.0.*

Shows how the catalogue stands and loads the optional BrickLink item lists. The catalogue (`catalogue.db`, beside the collection) is built and updated with `python -m brickwork.store4`; these two commands are the same operations under the app's name.

```text
brickwork catalogue status
brickwork catalogue import bricklink --from DIRECTORY
```

`status` prints the catalogue's builds, the activations in the collection, the last reconcile, and the newest Rebrickable download. `import bricklink` builds a new catalogue with the BrickLink item lists found in `DIRECTORY`, activates it, and reconciles the collection with it. The Rebrickable download and build are `python -m brickwork.store4 --data DIR catalogue download` and `catalogue import`. The download includes `part_mappings.csv.gz` and `color_mappings.csv.gz`, which give the LDraw part and colour numbers; a catalogue copied in by hand needs `catalogue reconcile` once. **Tools & Admin → Maintenance → Catalogue** does the download, the build, the rebuild and the reconcile from the browser, and **Maintenance → BrickLink item lists** loads the BrickLink lists ([Settings and maintenance](../how-to/settings-and-maintenance.md#catalogue)). The app also reconciles a catalogue that is not reconciled yet when it starts, and `brickwork worker` does the same.

## ldraw3d

Converts one LDraw model to the files the 3D viewer reads. The app runs the same converter in the background ([The pipeline for 3D models](../brickwork/3d-pipeline.md)); you do not need it in normal use. It is a module of its own, not a `brickwork` command.

```text
python -m brickwork.ldraw3d MODEL LIBRARY OUT_DIR NAME [--library-release R] [--credit-json JSON]
```

| Argument | What it is |
| --- | --- |
| `MODEL` | The `.ldr` or `.mpd` model file. |
| `LIBRARY` | The LDraw parts library folder, the one that holds `LDConfig.ldr`. |
| `OUT_DIR` | An existing folder for `NAME.glb`, `NAME.glb.gz` and `NAME.bw.json`. |
| `NAME` | The base name of the three files. |
| `--library-release` | The library release, copied into the credit. |
| `--credit-json` | The credit as a JSON object, or `@file` for a file that holds one. |

On success it prints statistics as JSON and exits with `0`. A usage error or a failed conversion prints the reason on standard error and exits with `1`.

## sources

*Since 0.5.0.*

Shows each source with its key state (never the key), its daily budget, and the calls used today.

```text
brickwork sources status
```

## import

*Since 0.5.0.*

Queues the normal import of one item (a BrickLink type letter and a number, or the Rebrickable number) and runs it here, printing the progress. The item must be one Brick Work knows.

```text
brickwork import {S,P,M,G,B,C,I,O} ITEM_NO
```

## jobs

*Since 0.5.0.*

Lists the item jobs, newest first, or only the ones with a failed step. `retry` puts the failed steps of a job (or one step) back and runs the job here.

```text
brickwork jobs [--failed]
brickwork jobs retry JOB [STEP]
```

## brickset

*Since 0.5.0.*

Fetches Brickset's properties and retail price for the given sets, or for every set you hold or want when none is given. It runs each set's `metadata` step here and counts against Brickset's daily budget.

```text
brickwork brickset refresh [SET ...]
```

## prices

*Since 0.5.0.*

Fetches BrickLink's new and used prices for one set you hold or want. It runs the set's `market_price` step here.

```text
brickwork prices refresh SET_NUM
```

## trim-prices

*Since 1.3.0.*

Trims the stored BrickLink price replies once. It removes the list of single sales (`data.price_detail`) and every successful reply that a newer one of the same price query replaces. Prices and price history do not change. The container entrypoint runs it before the server starts. Without Docker, stop the app before you run it.

```text
brickwork trim-prices [--json]
```

Before it deletes anything, it writes a backup named `brickwork.db.before-price-trim-<time>` beside the database. It never deletes a finished backup. Then it trims the replies and runs `VACUUM`, which makes the file smaller. If there is too little space for `VACUUM`, the replies are trimmed and the next run tries that step again. An interrupted run is continued by the next one. If the command is killed while `VACUUM` runs, `VACUUM` may finish by itself, and a new run is refused until then. When the trim is already done, the command changes nothing. A read-only instance changes nothing either.

The exit status is 0, or 1 when the trim is refused (for example when there is too little space for the backup) or when `VACUUM` finds the database damaged. The disk space it needs is in [Upgrade Brick Work](../how-to/upgrade.md#130-smaller-price-data).

## settings

*Since 0.5.0.*

Shows the preferences in force and changes one.

```text
brickwork settings show
brickwork settings set KEY VALUE
```

`KEY` is one of `bricklink_region`, `bricklink_currency`, `incomplete_discount_pct`, `retail_country`, `source_priority`, `part_list_grouping`, `language` (`auto`, `en` or `de`), `part_group_overrides`, `rebrickable_lost_parts_rule` (`add_only`, `per_part`, `per_set` or `everything`), or `import_order:KIND` with `KIND` one of `set`, `part`, `minifigure`, `instructions`, `box`, `gear`, `book`, `catalog`. The two orders are JSON: `source_priority` is `{"pictures": {"part": ["bricklink"]}}`-shaped (see **Settings** in Tools & Admin), an import order lists the six steps once each. `language` is the language of the app's pages: `auto` (the default) means your browser's language, else English. German is not offered yet, so `de` can be stored but has no effect until then. The BrickLink region and currency are locked once chosen; `BW_PRICE_SETTINGS_LOCK=0` unlocks them.

## sync

*Since 0.5.0; on the 4.0 store since 4.0.*

Collection sync with Rebrickable and Brickset ([Sync with Rebrickable, Brickset and Brick Owl](../how-to/sync-collection.md)). The command line does not take Brick Owl yet. Row keys of a plan name an item: `owned:ITEM_ID` or `wanted:ITEM_ID`.

```text
brickwork sync {rebrickable,brickset} {status,lists,link,pull,send,connect,paste,remove,test} [options]
```
`--lost-parts on|off` (with `link` or a pull plan) sets the remembered switch "Bring in Lost Parts" of a Rebrickable pull. `--pick SET=COPY_ID` (repeat, with `pull --apply`) names the copy that takes the Lost Parts of a set with several copies.
