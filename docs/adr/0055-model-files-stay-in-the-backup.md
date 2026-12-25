# 0055. The model folder stays in the backup

- **Status:** accepted; amends [0032](0032-instruction-downloads.md) (its backup proposal)
- **Date:** 2026-12-25
- **Decided by:** brick-work session, in [#1862](https://github.com/Ulef1005/brick-work/issues/1862)

## Context

[0032](0032-instruction-downloads.md) proposes to leave files that can be downloaded again out of the backup. Models from the LDraw OMR can be downloaded again. Since [0054](0054-own-models-in-the-set-model-table.md) the folder `data/models/` also holds model files of the user's own, and no download brings those back.

## Decision

- **`data/models/` stays in the backup as a whole.** A rule that leaves out only the downloaded files would have to name them one by one.
- **An own file is never deleted by the app.** It lies in `data/models/own/` under the sha256 of its bytes. Removing a model or undoing an add keeps the file, and two sets with the same file share it.
- **A Studio file is stored twice:** the upload as it came, and the LDraw text taken out of it.

## Consequences

- A restore of the database and the media folder brings the user's own models back.
- The folder only grows. One file is at most 5 MB.

## Links

- Issues: [#1554](https://github.com/Ulef1005/brick-work/issues/1554), [#1862](https://github.com/Ulef1005/brick-work/issues/1862)
- Code: `brickwork/core/own_models.py`
- How to: [back up and restore](../how-to/back-up-and-restore.md)
