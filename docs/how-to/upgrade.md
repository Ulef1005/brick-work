---
audience: user
verified: 1.0
---

# Upgrade Brick Work

*Since 0.9.0.*

Do this when a new version is out and you want to move to it. Most upgrades need nothing from you: start the new version and it brings the collection along. The one exception is the move from 0.5.x to 0.6.0, which you run yourself.

**1.4.0:** The schema changes from 4.12 to 4.17, and there is no way back without a backup. Stop Brick Work and copy `brickwork.db` and `catalogue.db` first, with any `-wal` files beside them. Then read [After moving to 1.4.0](#after-moving-to-140).

**From 1.2.2 or older:** 3D models do not appear by themselves after the upgrade. Press **Set up 3D models** once on **Manage → Tools & Admin** ([After moving to 1.3.0](#after-moving-to-130-3d-models)).

## Before you upgrade

1. Back up. Stop Brick Work (with Docker: `docker compose stop`) and copy `brickwork.db` and `catalogue.db` together, with any `-wal` files beside them. Copy `secret.key` (if you have one), your settings file and the media folders too. [Back up and restore](back-up-and-restore.md) lists them. **Export database** alone is not enough to go back, because it does not hold the catalogue. From 1.5.0 on, a [move file](back-up-and-restore.md#restore-or-move-with-a-move-file) holds both databases and is an easier copy, but without API tokens and stored keys. A version older than 1.5.0 cannot take it in: unzip it and put both files back by hand.
2. Read the entry for the new version in the [changelog](https://github.com/Ulef1005/brick-work/blob/main/CHANGELOG.md). It names any step you must take.

The backup is also the way back. An upgrade that changes the schema is one-way.

## The copy Brick Work makes

*Since 1.5.0.*

Before an upgrade changes the schema, Brick Work copies the database beside itself. The name is `brickwork.db.before-upgrade-<old version>-<time>`, for example `brickwork.db.before-upgrade-4.17-20270101T120000000000Z`. On a large database the first start takes longer.

The copy does not hold the catalogue. So you still stop the app and copy both databases first, as above. This copy is the net below that.

- **Free space:** the size of the database with its `-wal` file, plus 64 MB. With too little space, the log names the bytes needed, and the upgrade goes on without a copy. Do you come from 1.2.2 or older, with price data to trim? Then the first start needs space for two copies: the [backup before the trim](#130-smaller-price-data) and this one.
- **How long it stays:** the newest copy stays. Older ones are removed after a successful upgrade. You can delete it after you have checked the collection. If an upgrade stops halfway and a later start finishes it, two copies stay until the next upgrade is completed. They are the one of the version you came from and the newest one. Older copies also stay when a start could make no copy. If the first start could make no copy, and a later start makes one in the middle of the upgrade, there is no copy of the version you came from. Then your own copy is the way back.
- **The lock file:** a small file `brickwork.db.upgrade.lock` stays beside the database. Leave it.

To use the copy, see [The copy before an upgrade](back-up-and-restore.md#the-copy-before-an-upgrade).

## What each version does

| From | To | Schema | What runs | Going back |
|---|---|---|---|---|
| 0.5.x | 0.6.0 | 3.3 to 4.0 | You run [`brickwork migrate4`](../reference/cli.md#migrate4) on a copy. It writes a new file and checks it before it publishes. The 3.3 file is never changed. | Keep the 3.3 file and start 0.5.x on it. |
| 0.6.0 | 0.7.0 | 4.0 to 4.1 | In place, at the first read/write start. | Restore the backup. 0.6.0 cannot open a 4.1 file. |
| 0.7.0 | 0.8.0, 0.8.1 | none (stays 4.1) | Nothing. | Start the older version on the same file. |
| 0.8.x | 0.9.0 | 4.1 to 4.2 | In place, at the first read/write start. | Restore the backup. 0.8.x cannot open a 4.2 file. |
| 0.9.0 | 1.0.0 | none (stays 4.2) | Nothing. | Start the older version on the same file. |
| 1.0.0 | 1.0.1 | none (stays 4.2) | Nothing. | Start the older version on the same file. |
| 1.0.x | 1.1.0 | 4.2 to 4.6 | In place, at the first read/write start, one step per version. It is one way: an older version refuses a 4.6 file. | Restore the backup. 1.0.1 and older cannot open a 4.6 file. |
| 1.1.0 | 1.1.1 | none (stays 4.6) | Nothing. | Start the older version on the same file. |
| 1.1.1 | 1.2.0 | 4.6 to 4.7 | In place, at the first read/write start. It is one way: an older version refuses a 4.7 file, so back up first. | Restore the backup. 1.1.1 and older cannot open a 4.7 file. |
| 1.2.0 | 1.2.1 | 4.7 to 4.9 | In place, at the first read/write start, one step per version (4.8: where a row came from; 4.9: rating and priority). It is one way: an older version refuses a 4.8 or 4.9 file, so back up first. | Restore the backup. 1.2.0 and older cannot open a 4.8 or 4.9 file. |
| 1.2.1 | 1.2.2 | none (stays 4.9) | Nothing. | Start the older version on the same file. |
| 1.2.2 | 1.3.0 | 4.9 to 4.12 | In place, when the app or a command first opens the file for writing, one step per version. 4.10 adds 3D models of sets. 4.11 adds stand-ins. 4.12 adds the stock row a stand-in was taken from. Brick Work also [trims stored price data](#130-smaller-price-data). It is one way, so copy `brickwork.db` and `catalogue.db` first. | Restore both copies and start 1.2.2 on them. 1.2.2 cannot open a 4.10, 4.11 or 4.12 file. |
| 1.3.0 | 1.3.1 | none (stays 4.12) | Nothing. | Start 1.3.0 on the same files. No restore is needed. |
| 1.3.1 | 1.4.0 | 4.12 to 4.17 | In place, when the app or a command first opens the file for writing, one step per version. 4.13 adds the build state of a copy and lent parts. 4.14 adds models from your own files. 4.15 adds custom sets. 4.16 adds the instruction folder. 4.17 adds saved views. It is one way, so copy `brickwork.db` and `catalogue.db` first. | Restore both copies and start 1.3.1 on them. 1.3.1 and older cannot open a 4.13 to 4.17 file. |

**Moving to 1.3.0 or later** (from 1.2.2 or any older version). Before you start the new version, stop Brick Work and copy `brickwork.db` and `catalogue.db` together, with any `-wal` files beside them. Copy `secret.key` (if you have one) and the media folders too. **Export database** does not hold the catalogue, so it is not enough here. No older version can open the upgraded file. To go back, restore both database copies and run them with the image of the version you came from, as in [Go back](#go-back).

You can skip versions from 0.6.0 on. Starting 0.9.0 on a 4.0 file runs both in-place steps one after the other, each in its own transaction. A step that fails leaves the file at the version before it. From 0.5.x you always run `brickwork migrate4` first, and it writes the schema of the version you are moving to.

A read-only instance (`BW_READ_ONLY`) never upgrades a file. Start the new version read/write once, then switch.

If an older version refuses a newer file, its message may say a 3.3 file must be migrated. Do not run `migrate4` on a 4.x file: it reads only a 3.3 file. Restore the backup instead.

## From 0.5.x

1. Stop Brick Work 0.5.x, so that everything it wrote is in `brickwork.db` and not only in `brickwork.db-wal`. Then make a copy of the 3.3 `brickwork.db`. Never copy the file while the app runs.
2. Run `brickwork migrate4` on the copy, with the `catalogue.db` and the mapping files it needs. The arguments and the exit statuses are in [Commands](../reference/cli.md#migrate4).
3. Read the report folder. Rows that need a decision stop the run.
4. Put the new file in place as `brickwork.db`, beside `catalogue.db`, and start the new version.

## 1.3.0: Smaller price data

Brick Work used to store every single sale in BrickLink's price replies, and nothing read them. On large collections the database grew past 1 GB. From 1.3.0 on, the single sales are not stored. A new successful reply replaces the older one of the same price query. Your prices and the price history do not change.

The old data is trimmed once:

- **With Docker**, this runs at the first start, before the server. The app cannot be reached until it ends. On a large database it can take minutes, and Docker may show `unhealthy` for that time. Some tools restart unhealthy containers, for example Docker Swarm or autoheal. Switch such a tool off for this first start. Otherwise it can stop the trim again and again.
- **Without Docker**, stop the app, run [`brickwork trim-prices`](../reference/cli.md#trim-prices), and start the app. Until you do, the old replies stay and a warning is logged at each start.

You can interrupt the trim: the next run continues. A read-only instance changes nothing.

As an example, on a 1.3 GB database the first start took about 80 seconds. The database shrank to about 60 MB, and the backup was 1.3 GB.

**The backup.** Before anything is deleted, Brick Work writes `brickwork.db.before-price-trim-<time>` beside the database. It is as large as the database. Brick Work never deletes a finished backup. Delete it yourself after you have checked the collection ([more about this file](back-up-and-restore.md#the-backup-before-price-data-is-trimmed)). The removed single sales and older replies cannot be fetched from BrickLink again; they are then only in the backup file and are gone when you delete it.

**Free disk space.** The trim needs space twice, each time plus 64 MB:

| Step | Free space needed | If there is too little |
|---|---|---|
| Backup | The size of the database, with its `-wal` file | Nothing is deleted and the app starts. The log names the bytes needed. The next start tries again. |
| Making the file smaller (`VACUUM`) | About twice the size of the data left after the trim | The replies are trimmed, but the file stays large. The next start tries again. |

Without Docker, "the next start" means the next time you run `brickwork trim-prices`.

**Still copy `brickwork.db` yourself before you upgrade.** With Docker, the trim makes its backup before the schema upgrade, so you can also use that file to go back to 1.2.2. It holds no catalogue; for that file, keep the `catalogue.db` you have. But a backup is made only when there is something to trim. With no stored price replies to trim, no backup file exists, and the app still upgrades the database. If the backup could not be made at that start, the app upgrades the database anyway. A later backup then has the newer schema, which 1.2.2 cannot open.

On a large database, stop Brick Work and copy the file instead of using **Export database**. The export needs about three times the database size in memory.

## Move to the new version

With the Docker install, check out the release you want by its tag, then pull its image and restart. From 1.0.0 on, `compose.yaml` names the published image; up to 0.9.0 it builds from source, so use `docker compose build` there:

```sh
git fetch
git checkout v1.4.0
docker compose pull         # 0.9.0 and older: docker compose build
docker compose up -d
```

Your `data/` folder stays where it is. Without Docker, update the source the same way and restart the app.

From 1.0.0 on, you can check the published image before you start it, with the [GitHub CLI](https://cli.github.com/) and that release's version for `VERSION`:

```sh
gh attestation verify oci://ghcr.io/ulef1005/brick-work:VERSION --owner Ulef1005
gh attestation verify oci://ghcr.io/ulef1005/brick-work:VERSION --owner Ulef1005 \
  --predicate-type https://spdx.dev/Document/v2.3
```

The first command checks the build provenance: the image was built by this repository's release workflow from that tag. The second checks the software bill of materials (SBOM, in SPDX) attached to the same image, which lists the packages inside it. Both print the verified attestation; a failure means the image did not come from this repository's release, so do not start it.

## Check the result

1. Open `/api/v2/health` (no token). It shows the app version and the schema, for example `"app": "1.4.0"` and `"schema": "4.17"`. `/api/v1/health` answers the same.
2. Run `brickwork check` (with Docker: `docker compose exec brickwork brickwork check`), or press **Run integrity check** under **Manage → Tools & Admin → Maintenance → Backup and database check**. Both must pass.
3. Open **Sets** and compare what you see with your last export if you kept a note of the counts.

## After moving to 1.4.0

*Since 1.4.0.*

Your sets, parts, storage and prices stay as they are. The upgrade only adds empty tables and fields, so nothing needs to be set up again.

- **Build state:** every copy starts without one. Set it on the set's page, or for many copies at once with [Edit many at once](edit-many-at-once.md).
- **Exports for an older version:** leave **Views** out of a complete export that 1.3.1 or older should read.
- **Optional:** [connect a folder with your instruction PDFs](add-a-box-or-instructions.md#read-pdfs-from-a-folder), or [load a fan build](load-a-build-from-back-of-the-box-builds.md). Both do nothing until you switch them on.

## After moving to 1.3.1

*Since 1.3.1.*

- **3D models:** did sets come in through Sync or an import with 1.3.0? Then press **Find and download 3D models** once on **Manage → Tools & Admin**. From 1.3.1 on, Brick Work looks for their models by itself.
- **Pictures:** Brick Work makes the previews of small pictures again. The first visit still loads the old files; later visits load far less data.

## After moving to 1.3.0: 3D models

The upgrade adds the tables for 3D models but no models. Press **Set up 3D models** on **Manage → Tools & Admin**. It downloads what is missing and then builds the models of your sets in the background. If there is no such button because the parts library and part numbers are already there, press **Find and download 3D models**. Later, new sets get their model by themselves, whether you add them on the **Add** page, pull them with Sync or import them. In 1.3.0 this worked only on the **Add** page. For sets that came in through Sync or an import with 1.3.0, press **Find and download 3D models** once. On a collection of 211 sets, on a desktop computer, the set-up took about a minute and a half and the downloads and conversions about 13 minutes more. A small home server is slower.

**Known issue:** while the catalogue is built during the set-up, about a minute and a half or more, Brick Work may not respond. Wait for it and do not restart it.

**Up to 1.4.0:** a manual catalogue **Rebuild** dropped the part lists, theme and picture of entries Rebrickable has retired, also ones you own. Later versions keep them for everything in your collection. On 1.4.0 or older, before you rebuild, stop Brick Work and copy `brickwork.db` and `catalogue.db`, with any `-wal` files beside them. To go back, stop it and put both copies back together; changes made after the copy are lost. Putting only the old catalogue file back does not work.

It needs about 800 MB of disk. That is the unpacked LDraw parts library (550 to 630 MB), the models (about 100 MB for 67) and a kept copy of the previous catalogue. The app used up to about 700 MB of memory while it ran. Not every set has a model: 63 of those 211 sets did.

## Go back

Stop Brick Work, put the backed-up `brickwork.db` and `secret.key` (if you have one) back, and after 1.3.0 the backed-up `catalogue.db` too. Move any `-wal` and `-shm` files beside the newer databases out of `data/`, so they are not read with the old ones; then put back the `-wal` files you copied, if there were any. Restore the two databases from the same copy: from 1.3.0 on, treat them as a pair, because an older `catalogue.db` beside a newer collection is refused. The [backup made before the trim](back-up-and-restore.md#the-backup-before-price-data-is-trimmed) is the exception: it works with the `catalogue.db` you have. Then check out the older version's tag, and refresh the image before you start it. For 0.9.0 and older, run `docker compose build`: their `compose.yaml` builds from source. From 1.0.0 on, run `docker compose pull`. Then run `docker compose up -d`. Without that step, Docker starts the newer image again, and it upgrades the restored file once more. Changes made after the upgrade are not in the backup. [Back up and restore](back-up-and-restore.md#restore) has the details.

**After going back from 1.3.0**, what the 3D set-up downloaded stays in `data/`: `catalogue.db.prev`, `catalogue-src/ldraw`, the models and `catalogue-job.json`. 1.2.2 runs with them there. You can leave them for a later upgrade.

## What next

- [Back up and restore](back-up-and-restore.md) for the backup itself.
- [Settings and maintenance](settings-and-maintenance.md) for the catalogue and the checks.
