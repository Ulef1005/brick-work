---
audience: user
verified: 0.9
---

# Back up and restore

*Since 0.5.0.*

Do this before an upgrade, before a large import, and on a regular schedule. A backup has two parts: the database snapshot and the media folder. *Since 1.5.0.* A [move file](#restore-or-move-with-a-move-file) holds the database and the catalogue in one file.

## Export the database

1. Open **Manage → Tools & Admin → Maintenance → Backup and database check** (the **Database** page).
2. Press **Export database**.
3. Keep the downloaded `brickwork.db` somewhere outside the Brick Work folder.

The export is a consistent copy of the whole database, taken while the app runs. It is one SQLite file that opens on its own. You don't need to stop Brick Work first.

`brickwork.db` is a SQLite file in WAL mode. Copy the bare file only with Brick Work stopped. While it runs, use the export, never a plain file copy.

The export leaves out:

- **Your source keys.** BrickLink, Rebrickable and Brickset keys never leave the app, not even encrypted. Keep your keys somewhere safe so you can enter them again.
- **API tokens** (since 1.5.0). The database export and the API export leave them out. Make them again after a restore.
- **Media.** Pictures, thumbnails, your own photos, instruction PDFs, identification thumbnails and 3D models are files, not database rows. See below.
- **The catalogue.** Rebrickable's catalogue is the separate file `catalogue.db` beside the database. It can be built again from Rebrickable's download, so it is not part of the export. Keep `data/catalogue-src/` (the downloaded files, so a rebuild works offline) and `data/mappings/` (your own mapping files, if you have any) with the media.
- **The part search index.** The file `part_search.db` beside the database holds the words Brick Work looks up parts by. It is made from the catalogue, so it is not part of the export and need not be in your backup. If it is missing, Brick Work makes it again by itself in the background.
- **3D shapes of single parts.** The folder `data/part-shapes` holds the 3D shapes of single parts. Brick Work makes them from the LDraw parts library when they are missing, and keeps at most about 200 MB, so it need not be in the backup.
- **Sign-in state.** The file `sign-in.json` (and `sign-in.lock`) beside the database holds which browser sessions are still valid, and your [second factor](secure-your-sign-in.md) if you set one up. It need not be in the backup: Brick Work makes it again, and you log in again. A new file has no second factor, so set it up again.

An exported database beside a newer or older `catalogue.db` can be refused, because the two do not belong together. So before an upgrade or a **Rebuild**, stop Brick Work and copy `brickwork.db` and `catalogue.db` together, with any `-wal` files beside them.

An export from the Tools page is recorded in the event log. On a read-only instance (`BW_READ_ONLY`) the export still works and records nothing.

### Through the API

`GET /api/v2/database/export` returns the same snapshot. It is not recorded in the event log; only the export from the Tools page is. It needs a token with the `admin` scope, here in the shell variable `TOKEN`:

```sh
curl -H "Authorization: Bearer $TOKEN" -o brickwork.db \
  http://127.0.0.1:3333/api/v2/database/export
```

If known credentials would still be in the copy, the API refuses with `409` instead of sending it.

## Automatic backups

*Since 1.5.0.*

Brick Work can write backups by itself. Set `BW_AUTO_BACKUP=1` and restart it.

- It writes a file into `data/backup/`, the `backup` folder beside the database. The name is `brickwork-backup-<time>.zip`.
- It writes one at the start, when the newest is older than 6 hours, and then once a day.
- Each file is checked before it counts.
- The newest two are kept. Other files in the folder are never touched.
- Before older files are removed, the older one that is kept is read in full. When it is damaged, it does not count, and the next older one is kept as well.
- When a backup fails, the older ones stay. The log says why. Brick Work tries again a day later or at the next start.

It needs:

- free space of about three times the size of the database plus five times the size of the catalogue
- a file system with file locks
- `data/backup` as a real folder, not a link
- a built catalogue

A read-only instance (`BW_READ_ONLY`) writes nothing.

### Copy a running install from the host

Copy these while Brick Work runs:

- `data/backup/`, beside the database
- `data/images/own` (your own photos), under the media root
- `data/instructions` (instruction PDFs), under the media root
- `data/models/own` (your own models), under the media root

With `BW_MEDIA_PATH`, the last three lie there.

- Do not copy `brickwork.db` itself while Brick Work runs.
- Leave out files and folders in `backup/` whose name starts with a dot. They are not finished. A backup that was stopped can leave a working folder there with a full copy of the database, API tokens and encrypted keys included.
- Only the owner can read the backup files. So the copy may have to run as that user or as root.
- A backup on the same disk does not help when the disk fails. Copy it to another disk or machine.

The backup file holds **no API tokens and no source keys**. Keep your keys and `data/.env` apart, and make the tokens again after a restore.

An instruction folder that you connect with `BW_INSTRUCTION_FOLDER` is not included. Back it up yourself.

### Restore from an automatic backup

1. Start the new install once. It makes `data/restore/`.
2. Put the folders `data/images/own`, `data/instructions` and `data/models/own` back in the same places.
3. Put the newest `brickwork-backup-<time>.zip` in `data/restore/`. Put no other file there.
4. Restart Brick Work: `docker compose restart brickwork`.
5. Make your API tokens again and enter your source keys again.
6. Run `docker compose exec brickwork brickwork check`.

For the details, see [Restore or move with a move file](#restore-or-move-with-a-move-file).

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

**Your researched facts are not in the backup** (since 1.5.0). The file `trivia/facts.jsonl` beside the database is not part of the export, the automatic backups or a move file. Keep the file you imported and [import it again](browse-your-sets.md#add-your-own-researched-facts) after a restore.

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

### Restore or move with a move file

*Since 1.5.0.*

A move file holds the database and the catalogue. It replaces both in the new install. Nothing is merged.

1. On the old machine, write the file. Use your own name for `<name>`:

    ```sh
    docker compose exec brickwork brickwork move export --output /app/data/<name>.zip
    ```

   The file is then on the host in `./data`. Only its owner can read it.
2. Copy your own photos, instruction PDFs and own models to the same place in the new install. These are the folders `data/images/own`, `data/instructions` and `data/models/own` under the [media root](#back-up-the-media-folder). The move file holds no media. You may copy the other media folders too, so that Brick Work need not fetch them again (see **Missing files** below). Connect the media folder before you restart in step 4.
3. Put the move file in `data/restore/` of the new install. Brick Work makes that folder at its first start. Put only one file there. The user that Brick Work runs as must be able to read it.
4. Restart Brick Work: `docker compose restart brickwork`.
5. Make your API tokens again and enter your stored source keys again. Keys set in the environment and the sign-in stay those of the new install.

Then run `docker compose exec brickwork brickwork check`.

**Missing files.** After a move, Brick Work looks once, in the background, for files that are missing. It fetches pictures and downloaded 3D models again from their sources, within the usual limits, so a big collection can take days. When one source no longer has a picture, the picture of the next source takes its place. Without a 3D model source, the models wait for **Find and download 3D models**.

Your own photos, instruction PDFs and own models cannot be fetched. The log lists what is missing (the first 20 names and the total). The entries stay: copy the files to the same place.

Connect the disk with the pictures before the first start after a move. When the media folder cannot be read, nothing is fetched and the next start tries again. But an empty folder looks like missing files, and Brick Work would download them again.

**The old files.** The old database, its `-wal` and `-shm` files and the old catalogue go together to `data/replaced/<time>/`. Copies made before earlier upgrades go there too. So does the part search index (`part_search.db`), and Brick Work makes a new one. The automatic backups of the old collection go to `data/replaced/<time>/backup/`, so the new collection gets its own at once. The file that was taken in is in `taken-in/` in that folder. Brick Work never deletes that folder. Delete it yourself after you have checked your collection. It holds your stored source keys in encrypted form and API token hashes, so do not share it.

**To go back:**

1. Stop Brick Work.
2. Move the present `brickwork.db` and `catalogue.db` out of `data/`, with any `-wal` and `-shm` files beside them. Move the present `part_search.db` out too.
3. Move the files of `data/replaced/<time>/` back to `data/`. The files in `backup/` there go back into `data/backup/`. Leave `taken-in/` where it is.
4. Start Brick Work.

Changes made after the move are not in the old files.

**If something goes wrong:**

- **The file is refused.** Nothing changes, and the log says why. The file stays in `data/restore/` and is checked again at each start until you take it away. With more than one file there, none is taken in.
- **The process is stopped half way.** The next start finishes or undoes the move. Do not delete the folder `data/.take-in`.
- **Something else uses the database.** When another process of Brick Work uses it, the start goes on with the old database, and the next start tries again. After a move that was stopped half way, Brick Work does not start until the other process has ended. Older versions of Brick Work and other programs do not hold the lock, so stop them yourself.

**Good to know:**

- `data`, `data/restore` and `data/replaced` must be on one disk. Do not give one of them a mount of its own. `data/backup` must be on that disk too, when automatic backups are in it during a take-in. The file system must also support file locks.
- A move file made by a newer Brick Work is refused. One of an older version is taken in and then upgraded, with [the copy before the upgrade](#the-copy-before-an-upgrade).
- A bare `brickwork.db` (an export or a backup copy) can go in `data/restore/` too. Its name must end in `.db`, so rename a backup copy first. Do not use a plain copy of a database that was running. The old catalogue is moved away with the old database, so build it again under **Manage → Tools & Admin → Maintenance → Catalogue** ([how](settings-and-maintenance.md#catalogue)).
- A read-only instance takes nothing in. After a move that was stopped half way, turn `BW_READ_ONLY` off for one start.

### Restore by hand

This is still the way for a plain copy, and for going back to an older version.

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
