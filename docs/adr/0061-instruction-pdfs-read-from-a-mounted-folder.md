# 0061. Instruction PDFs read from a mounted folder

- **Status:** accepted; amends [0033](0033-instruction-thumbnails.md) (where a preview lies) and [0057](0057-uploaded-files-stay-in-the-backup.md) (what the backup holds)
- **Date:** 2026-12-28
- **Decided by:** brick-work session, in [#1458](https://github.com/Ulef1005/brick-work/issues/1458)

## Context

People keep their instruction PDFs in a folder of their own, often on a NAS and often many gigabytes. Uploading them one by one copies every file into the data folder. An uploaded file is found by its sha256 name and is at most 20 MB.

## Decision

- **Brick Work reads the PDFs where they are, in one mounted folder:** `/app/instructions`, or the folder `BW_INSTRUCTION_FOLDER` names. It never writes to it, renames in it or deletes in it, and the mount can be read-only.
- **A new table `instruction_folder_file` (schema 4.16) holds each file found:** path in the folder, size, time, and whether it is linked, ignored or missing.
- **A linked PDF is an ordinary `instruction_file` row**, so the set's page, archive, Undo and merges keep working. Its `path` is one random key per linked row, `data/instructions/folder/<uuid>.pdf`, written once and never changed. No PDF is stored under that key, only its preview (`.thumb.png`). The real file is always found through `instruction_folder_file.file_id`.
- **Every part of a path is opened without following links**, and the open file is used, never the path again. The mounted folder itself may be a link; nothing below it may.
- **The folder is not in the backup.** It is the user's own folder, and the user backs it up.
- **When a file goes missing, its row and its link stay and `missing_at` is set.** The set still lists the PDF, a download answers 404, and it works again when the file is back. An incomplete scan, a folder that cannot be reached or one that is suddenly empty marks nothing missing.

## Consequences

- The 4.15 to 4.16 step adds one empty table. No existing row changes. Nothing writes the table yet; the scan comes later in #1458.
- A restore of the database and the media folder brings the links back, but not the PDFs. They open again when the folder is mounted.
- The same content twice in the folder gives two entries, because nothing is hashed.
- Previews of linked PDFs lie in the data folder and are derived, as in 0033. A linked PDF over 20 MB opens but has no preview.
- The table is not in `AUTOINCREMENT_TABLES`: that check runs before the upgrade and would refuse every older file. The database refuses an absolute path, an empty or `.` part, one with `..` and a duplicate; the safe open does the rest.

## Links

- Issues: [#1458](https://github.com/Ulef1005/brick-work/issues/1458), [#1991](https://github.com/Ulef1005/brick-work/issues/1991)
- Code: `brickwork/store4/instruction_folder.sql`
