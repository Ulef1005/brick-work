# 0052. BrickLink price replies are trimmed

- **Status:** accepted
- **Date:** 2026-12-22
- **Decided by:** the maintainer, in [#1757](https://github.com/Ulef1005/brick-work/issues/1757)

## Context

Decision 9 of the [data model](../data-model-4.0/data-model-design.md) said "API responses stay raw". Every reply is kept in `source_record`.

A BrickLink price-guide reply carries `data.price_detail`, a list of every single sale. Nothing in Brick Work reads it. Each refresh added another reply for the same price query. On large collections the database grew past 1 GB.

## Options considered

1. **Keep every reply raw.** It costs no work, but the database keeps growing with data that nothing reads.
2. **Trim price replies only.** It needs one exception to the rule and one trim of old data. The database gets smaller, and prices and price history do not change.

Recommendation: option 2, because the prices are already kept in their own tables.

## Decision

API replies stay raw, except BrickLink price replies. Those are stored without `data.price_detail`, and only the newest successful one per price query is kept.

## Consequences

- Old data is trimmed once by `brickwork trim-prices`. The Docker image runs it before the server starts, so the app cannot be reached meanwhile.
- Until that trim has run, older replies stay.
- The trim writes a backup beside the database before it deletes anything. Brick Work never deletes a finished backup; the user does.
- The trim needs free disk space for the backup and for `VACUUM`. With too little space, the app still starts and the next start tries again.
- `VACUUM` runs in a process of its own that holds the trim lock too, so killing the trim leaves no `VACUUM` without the lock.
- If `VACUUM` finds the database damaged, the command ends with an error. A busy database or a full disk is not an error: the next run tries again.
- Single sales can no longer be read from stored replies. A later feature that needs them must fetch them again and store them in its own way.
- Replies of all other kinds and sources stay raw. Another exception needs its own ADR.

## Links

- Issue: [#1757](https://github.com/Ulef1005/brick-work/issues/1757)
- Code: `brickwork/store4/price_trim.py`
- Related: [0016](0016-data-model-4.md), the 4.0 data model
