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
- **The copy of the version the user came from stays.** After a successful upgrade, the copy of that start remains, and the first copy of an upgrade that stopped halfway. All other finished copies are removed, each with a log line. Only regular files with one hard link whose whole name matches the pattern for this database are used again or removed; the database itself never is.
- **The lock file holds records while an upgrade is unfinished:** each is the name of a copy and the target schema version, one line each. Records are appended, and the last whole one that names a finished copy of this database counts, so a record that was cut off does not hide an earlier one. Its copy stays the first one while the collection is between the version of that copy and the target. Otherwise the copy of this start is the first one. So when no step was committed yet and the database changed between two failed starts, the newer copy of the same version is the recorded one: it is still the version the user came from, and it holds the latest data. When another release goes on with the upgrade, the target is renewed. A start without a copy never replaces the record by one of its own; it may renew the target, and after success it empties the file and removes no copy. Other content is ignored and is never a reason to delete. A lock file that is a link is not written. A successful upgrade empties the file.
- **When the record cannot be read or written,** that start removes no copy. A later start cannot know then which copy was the first one, and keeps only its own.

## Consequences

- An upgrade needs free space for one copy of the database, and the first start takes longer on a large one.
- An older Brick Work that is still running may write while the copy is made. Those changes may be missing from the copy, which is one reason why the user stops the app first.
- The catalogue is not copied. Users are still asked to copy `brickwork.db` and `catalogue.db` before an upgrade.
- When an upgrade over several versions stops halfway and a later start finishes it, two copies stay until the next upgrade is completed: the one of the version the user came from and the newest one.
- When the process dies after the last step but before the clean-up, the record stays. A normal start does nothing about it. The next upgrade sees that the target was reached, records its own copy and cleans up.
- Older copies stay when a start could make no copy.
- When the first start could make no copy, and a later start makes one in the middle of the upgrade, there is no copy of the version the user came from. The user's own copy is the way back then.
- A user who comes from 1.2.2 or older and has price data to trim needs space for two copies at that first start: the backup before the trim and this one.
- Files with more than one hard link are left alone.
- The copy holds the stored source keys in encrypted form, like the backup before the price trim.

## Links

- Issues: [#2043](https://github.com/Ulef1005/brick-work/issues/2043)
- Code: `brickwork/store4/upgrade_copy.py`, `brickwork/store4/backup_file.py`
