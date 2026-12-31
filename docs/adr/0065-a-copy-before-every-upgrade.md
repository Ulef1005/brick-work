# 0065. A copy before every upgrade

- **Status:** accepted
- **Date:** 2027-01-01
- **Decided by:** brick-work session, in [#2043](https://github.com/Ulef1005/brick-work/issues/2043)

## Context

An in-place upgrade changes the only database a user has, and there is no way back without a backup. The upgrade page asks users to stop the app and copy the databases first, but not everyone does. The price trim already makes a checked backup, only when there is something to trim.

## Decision

- **Before the first upgrade step, Brick Work copies the collection beside itself** as `<database name>.before-upgrade-<old version>-<UTC time>`, with SQLite's backup, so the `-wal` content is in it. The copy is written under a temporary name, checked (integrity check and old schema version), synced, and then given its final name. It is never more widely readable than the database.
- **Processes that start together take turns through a file lock** (`<database name>.upgrade.lock`), not a SQLite lock. A process that waits for a SQLite lock fails after 5 seconds, and the copy of a large file can take a minute. A process that gets the lock reads the version again and makes no copy for an upgraded file.
- **The upgrade goes on without a copy** when there is too little free space, the folder cannot be written, there is no file lock, or the copy fails its check. The log says why and how many bytes a copy needs. A start that worked before this change still works.
- **A copy with identical bytes is used again.** After a failed upgrade, the next start makes the copy under its temporary name and compares it with the finished copies of the same version. An identical one means the database has not changed, so no second copy stays.
- **One copy stays.** After a successful upgrade, only the copy of that start remains. Only regular files whose whole name matches the pattern for this database are removed.

## Consequences

- An upgrade needs free space for one copy of the database, and the first start takes longer on a large one.
- An older Brick Work that is still running may write while the copy is made. Those changes may be missing from the copy, which is one reason why the user stops the app first.
- The catalogue is not copied. Users are still asked to copy `brickwork.db` and `catalogue.db` before an upgrade.
- When an upgrade over several versions stops halfway and a later start finishes it, the copy that stays is the one of the version where it stopped. The version the user came from may not open it, so the user's own copy is the way back.
- The copy holds the stored source keys in encrypted form, like the backup before the price trim.

## Links

- Issues: [#2043](https://github.com/Ulef1005/brick-work/issues/2043)
- Code: `brickwork/store4/upgrade_copy.py`, `brickwork/store4/backup_file.py`
