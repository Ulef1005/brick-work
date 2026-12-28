# 0057. Uploaded PDFs and photos stay in the backup

- **Status:** accepted; amends [0032](0032-instruction-downloads.md) (its backup proposal); amended by [0061](0061-instruction-pdfs-read-from-a-mounted-folder.md) (the mounted instruction folder is not in the backup)
- **Date:** 2026-12-26
- **Decided by:** brick-work session, in [#1873](https://github.com/Ulef1005/brick-work/issues/1873)

## Context

[0032](0032-instruction-downloads.md) proposes to leave `data/instructions/` files that can be downloaded again out of the backup, and it asks for a review of the shared upload storage first. Uploads and downloads lie in the same folder. A file is named by its sha256, so its name does not say where it came from. A custom set's PDF and photo are the user's own, and no download brings them back.

## Decision

- **`data/instructions/` and `data/images/own/` stay in the backup as a whole.**
- **The app never deletes the file of a saved photo or PDF.** Replacing, removing, or undoing archives the row and keeps the file.
- **The API serves a custom set's photo and PDF only to a token with the `admin` scope.**

## Consequences

- A restore of the database and the media folder brings the uploaded PDFs and photos back.
- The backup also holds the downloaded PDFs.
- The folders only grow. One photo is at most 15 MB, and one uploaded PDF at most 20 MB.

## Links

- Issues: [#1873](https://github.com/Ulef1005/brick-work/issues/1873), [#13](https://github.com/Ulef1005/brick-work/issues/13)
- Code: `brickwork/core/custom_items.py`
- How to: [back up and restore](../how-to/back-up-and-restore.md)
