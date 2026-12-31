---
audience: user
verified: 0.9
---

# Back up and restore

*Since 0.5.0.*

Do this before an upgrade, before a large import, and on a regular schedule. A backup has two parts: the database snapshot and the media folder.

## Export the database

1. Open **Manage → Tools & Admin → Maintenance → Backup and database check** (the **Database** page).
2. Press **Export database**.
3. Keep the downloaded `brickwork.db` somewhere outside the Brick Work folder.

The export is a consistent copy of the whole database, taken while the app runs. It is one SQLite file that opens on its own. You don't need to stop Brick Work first.

`brickwork.db` is a SQLite file in WAL mode. Copy the bare file only with Brick Work stopped. While it runs, use the export, never a plain file copy.

The export leaves out:

- **Your source keys.** BrickLink, Rebrickable and Brickset keys never leave the app, not even encrypted. Keep your keys somewhere safe so you can enter them again.
- **Media.** Pictures, thumbnails, your own photos, instruction PDFs, identification thumbnails and 3D models are files, not database rows. See below.
- **The catalogue.** Rebrickable's catalogue is the separate file `catalogue.db` beside the database. It can be built again from Rebrickable's download, so it is not part of the export. Keep `data/catalogue-src/` (the downloaded files, so a rebuild works offline) and `data/mappings/` (your own mapping files, if you have any) with the media.
- **The part search index.** The file `part_search.db` beside the database holds the words Brick Work looks up parts by. It is made from the catalogue, so it is not part of the export and need not be in your backup. If it is missing, Brick Work makes it again by itself in the background.
- **3D shapes of single parts.** The folder `data/part-shapes` holds the 3D shapes of single parts. Brick Work makes them from the LDraw parts library when they are missing, and keeps at most about 200 MB, so it need not be in the backup.

An exported database beside a newer or older `catalogue.db` can be refused, because the two do not belong together. So before an upgrade or a **Rebuild**, stop Brick Work and copy `brickwork.db` and `catalogue.db` together, with any `-wal` files beside them.

An export from the Tools page is recorded in the event log. On a read-only instance (`BW_READ_ONLY`) the export still works and records nothing.

### Through the API

`GET /api/v2/database/export` returns the same snapshot. It is not recorded in the event log; only the export from the Tools page is. It needs a token with the `admin` scope, here in the shell variable `TOKEN`:

```sh
curl -H "Authorization: Bearer $TOKEN" -o brickwork.db \
  http://127.0.0.1:3333/api/v2/database/export
```

If known credentials would still be in the copy, the API refuses with `409` instead of sending it.

## Export what you own as a file

To open your collection in a spreadsheet or another tool, export it as a file. The database export above is complete but needs tools to read.

```bash
docker compose exec brickwork brickwork export set
docker compose exec brickwork brickwork export part --format bricklink
docker compose exec brickwork brickwork export part --format rebrickable
```

The file goes to standard output; add `> sets.csv` after the command to keep it in a file on your computer.

`csv` is Brick Work's own columns, one row per copy or loose stock row, with your star rating of a set in the last column. `bricklink` (wanted-list XML) adds up rows of the same item, colour and condition. `rebrickable` (CSV) adds up rows of the same item and colour. Both leave out a row that has no number on that site. The command prints how many rows it wrote and left out. Add a BrickLink or Rebrickable file again through **Add**, **File** to get the same sets and parts. Brick Work's own CSV is for reading, not for adding back. The API serves the same files at `GET /export/collection.csv`, `/export/collection.xml` and `/export/collection.rebrickable.csv`. See the [CLI reference](../reference/cli.md#export).

## Back up the media folder

Media lives in a `data/` folder under the media root: `data/images`, `data/thumbs`, `data/instructions`, `data/identifications` and `data/models` (your own photos are under `data/images/own`). The media root is `BW_MEDIA_PATH` if you set it, otherwise the folder that holds the database (`BW_DB_PATH`).

Copy those folders with your usual file backup. The database stores only relative paths, so the files must keep the same layout under `data/`. Your own model files are in `data/models/own`, and no download brings them back. Keep that folder with your backup: the complete export names your own models, but does not hold their files. You can leave out `data/omr/list.json`, the list of 3D models: Brick Work fetches it again. You can also leave out `data/part-shapes`, the 3D shapes of single parts: Brick Work makes them again from the LDraw parts library.

The photo and the PDF of a custom set, and every PDF you uploaded, are your own. They lie in `data/images/own` and `data/instructions`, and no download brings them back. Keep both folders in the backup.

**Your own instruction folder is not in the backup** (since 1.4.0). If Brick Work [reads PDFs from a folder](add-a-box-or-instructions.md#read-pdfs-from-a-folder), the database knows only which file belongs to which set. Back that folder up yourself. After a restore, connect the same folder with the same file names, and the PDFs open again.

Keep `secret.key` too if you copy the data folder or `brickwork.db` itself (a file copy, not the export above). Brick Work makes it beside `brickwork.db` the first time key entry is needed (opening Catalogues & keys or Get started step 2), and it is the key that encrypts them. Restore the two together: without the matching `secret.key` the stored source keys cannot be decrypted and must be entered again. If you set `BW_SECRET_KEY` instead, there is no file and that variable is what you keep. The database export and the API export leave out the stored source keys, so they need no `secret.key`.

Also keep your settings file (`data/.env`, or wherever you set your `BW_*` variables).

## Check the database

1. Open **Manage → Tools & Admin → Maintenance → Backup and database check** (the **Database** page).
2. Press **Run integrity check**.

The check reads the whole file, so it runs only when you ask. Afterward the page shows **Database checks passed** or **Database needs attention**, along with:

- the time of the check
- the integrity result of the collection and of the catalogue file
- the number of foreign key findings
- whether the two files belong together (**Collection and catalogue are a pair**, **Catalogue ids keep their born keys**, **Part lists exist in the catalogue**, **Digests agree**). A failure says what is wrong and the fix.
- the rows in each table

The result stays on the page until the next check.

The same check is available elsewhere:

- On the server: `brickwork check` (with Docker: `docker compose exec brickwork brickwork check`). It prints the same checks and exits with an error status when one finds a problem. Run it after you restore: it shows that the collection and the catalogue file come from one archive.
- Through the API: `GET /api/v2/database/check`, with an `admin` token.

Only the check in the app keeps its result on the **Database** page. On a read-only instance **Run integrity check** is switched off; use `brickwork check` instead.

## The backup before price data is trimmed

*Since 1.3.0.*

Brick Work 1.3.0 trims old BrickLink price replies once ([what it does](upgrade.md#130-smaller-price-data)). Before it deletes anything, it writes a full copy of the database beside it, named `brickwork.db.before-price-trim-<time>`. The copy is as large as the database was.

Unlike an export, this full copy holds your stored source keys, in encrypted form. Do not share it. A key that you remove in the app later is still in this file.

Brick Work never deletes a finished backup. You may delete it once the trim has finished and you have [checked the database](#check-the-database) and looked through your collection.

To restore it:

1. Stop Brick Work.
2. Move `brickwork.db`, `brickwork.db-wal` and `brickwork.db-shm` out of the folder, as far as they exist.
3. Copy the backup file to `brickwork.db`.
4. Start Brick Work.

This file holds no catalogue. You do not need an older `catalogue.db` for it: keep the one you have, even if it was rebuilt since. This also applies when you go back to 1.2.2.

Changes made after the backup are not in it. With Docker, the next start trims the restored file again. Without Docker, run `brickwork trim-prices` before you start the app.

## The copy before an upgrade

*Since 1.5.0.*

Before an upgrade changes the schema, Brick Work copies the database beside it, named `brickwork.db.before-upgrade-<old version>-<time>` ([what it does](upgrade.md#the-copy-brick-work-makes)).

Like the backup before the trim, it holds your stored source keys, in encrypted form. Do not share it. A key that you remove in the app later is still in this file.

To restore it:

1. Stop Brick Work.
2. Move `brickwork.db`, `brickwork.db-wal` and `brickwork.db-shm` out of the folder, as far as they exist.
3. Copy the copy to `brickwork.db`. If there are two copies, take the one whose name has the schema version you came from.
4. Put back the `catalogue.db` you copied before the upgrade. This file holds no catalogue.
5. Start the Brick Work version you came from ([Go back](upgrade.md#go-back) has the steps). The newer version would upgrade the file again.

Changes made after the copy are not in it.

## Restore

Brick Work has no restore button, API call or command.

From 1.3.0 on, put `brickwork.db` and `catalogue.db` back together, from the same copy, with Brick Work stopped. Move any `-wal` and `-shm` files of the newer databases out of `data/` first, then put back the `-wal` files you copied, if there were any. The [backup made before the trim](#the-backup-before-price-data-is-trimmed) is the exception and needs no catalogue copy. [Go back](upgrade.md#go-back) has the full steps.

An upgrade that changes the schema is one-way. 0.7.0 upgrades a 0.6.0 collection (schema 4.0) to 4.1 when it first opens it read/write. 0.6.0 cannot open a 4.1 file. To go back to 0.6.0, stop Brick Work, put the database snapshot you exported before the upgrade back as `brickwork.db`, and start version 0.6.0 of Brick Work. With Docker, check out its tag and run `docker compose build` first (0.9.0 and older build from source; from 1.0.0 on, `docker compose pull`). Otherwise the newer image starts and upgrades the file again. Changes made after the upgrade are not in that snapshot. If 0.6.0 refuses the file with a message about migrating, the file is still 4.1: do not run `migrate4` on it. 0.9.0 likewise moves a 4.1 file to 4.2, and 0.8.x cannot open it. The steps of every version are in [Upgrade Brick Work](upgrade.md).

## What next

- [Undo a change](undo-a-change.md) to take back a single wrong edit.
- [Connect an assistant](connect-an-assistant.md) to create an `admin` token for scripted exports.
- [Settings](../reference/settings.md) for `BW_DB_PATH`, `BW_MEDIA_PATH` and `BW_READ_ONLY`.
- [Commands](../reference/cli.md) for `brickwork check`.

## Derived instruction previews

Instruction thumbnails beside PDFs use the suffix `.thumb.png`. They are made from the PDFs, so a backup can leave out `data/instructions/*.thumb.png`. Keep the database and the original PDFs.
After restoring, start the app or worker. Startup queues missing previews, and jobs recreate them from the original PDFs.
A missing original PDF produces No image while preserving its file record. Restore the original PDF when needed.
