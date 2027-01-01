# 0068. Move files are taken in at the start

- **Status:** accepted
- **Date:** 2027-01-01
- **Decided by:** brick-work session, in [#2044](https://github.com/Ulef1005/brick-work/issues/2044)

## Context

A user who moves Brick Work to another machine needs the database and the catalogue from the same moment. Taking such a file in replaces the only database of the target. The file comes from outside, and the process can be stopped at any step.

## Decision

- **The move file is a zip with exactly `brickwork.db` and optionally `catalogue.db`, and no manifest.** Both are copied from one read transaction, so they are from the same moment. The databases say themselves what they are, so a manifest would only be a second thing to trust. The export removes API tokens (`api_token`), stored source keys (`source_key`, `source_key_previous`) and the old and new values of source key events. It writes the database with `VACUUM INTO`, so no freed page comes along. Then it searches the bytes of both files, which covers every table and column, for the removed hashes and ciphertexts and for the known secrets. A hit writes nothing. The check removes the same rows from its copy again, rewrites it and searches it for the removed hashes and ciphertexts, because the file may not come from our export.
- **A foreign file is judged without the app's connection,** on a private copy, because its content and its schema may be hostile. The zip has fixed members: at most two entries, no comment, no encryption, no links, stored or deflated only, a central directory of at most 64 KiB. The checked file is at most 8 GiB, and each member at most 16 GiB. The bytes are counted while they are read, not taken from the zip. Free space is checked first (twice the declared sizes plus a reserve) and again while reading. `trusted_schema` is off, triggers and views are disabled, and no extension is loaded. The file's own schema statements are replayed in memory, brought up with the upgrade steps of its version, and compared with a new schema. Only then are rows read, and the integrity check runs. A newer file, a damaged file and a foreign or mismatched catalogue are refused.
- **The swap is a start step and is never done while the app runs,** because open connections would go on with the old files. The user puts the file in `restore/`. The old files move to `replaced/<time>/`, and the work happens in `.take-in/`. Only renames change the user's files, all on one file system, so each step is whole or not done. A journal names every move before the first one. A stopped move goes forward. When a rename fails, the direction is written as undo, and it goes back. The entrypoint runs the take-in and then sets `BRICKWORK_TAKE_IN=done`, so that the app does not run it again and a restarted worker does not swap in the middle of the day. Without the entrypoint, the app runs it at its start. A refused file stays and is checked again at each start. Only one file is accepted, because Brick Work must not guess which one is meant. A read-only instance takes nothing in.
- **An in-use lock says who uses the database,** because a rename under a running process loses its writes. The app, MCP inside the app, every command that uses the database, the worker and the `VACUUM` child hold it shared. The take-in holds it alone and does not wait for it. The lock file is never deleted, because deleting it would be a race. Without file locks the app starts as before, and the swap is refused.
- **There is ONE ORDER OF LOCKS:** the in-use lock, then the lock of the price trim or of a catalogue build, then the upgrade lock. One order cannot deadlock. New code that opens the collection must hold the in-use lock. A child process that opens it gets the descriptor by `pass_fds`.
- **The meta key `taken_in`** holds the time and the file name. It marks a collection that moved.

## Consequences

- A move needs free space for the export, for the private copies at the check and for the old files that stay.
- The strict schema comparison refuses a database that somebody changed by hand.
- Processes of older versions and other tools hold no lock. The user stops them.
- `replaced/` grows until the user deletes it. It holds stored source keys in encrypted form and API token hashes.
- The copies made before earlier upgrades move to `replaced/` with the database they belong to. Backups made before a price trim stay where they are.
- The catalogue of the target is replaced as well. With a bare database the user builds it again.
- Stored source keys and API tokens are made again after a move.

## Links

- Issues: [#2044](https://github.com/Ulef1005/brick-work/issues/2044)
- Code: `brickwork/core/move.py`, `brickwork/core/take_in.py`, `brickwork/store4/use_lock.py`, `brickwork/store4/untrusted.py`
