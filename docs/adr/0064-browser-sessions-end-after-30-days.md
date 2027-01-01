# 0064. Browser sessions end after 30 days

- **Status:** accepted; amended by [0067](0067-second-factor-in-the-sign-in-file.md) (`BW_SECOND_FACTOR=off` sets a damaged file aside)
- **Date:** 2027-01-01
- **Decided by:** brick-work session, in [#2036](https://github.com/Ulef1005/brick-work/issues/2036)

## Context

A browser session stayed valid as long as it fitted the current password. It never ended by time, and nothing could end the sessions on all devices. A copied cookie therefore kept working until the password or the signing key changed.

## Decision

- **The sign-in state is a file, `sign-in.json`, beside the database.** It is not in the database: sessions are not collection data, a read-only instance needs to write it, and a restored backup must not bring old sessions back.
- **Every session carries the epoch of the file.** A new epoch ends every session.
- **A session ends 30 days after its sign-in,** however often it is used.
- **Sessions from before this decision are allowed for 30 days** from the first start. An epoch change ends the allowance, a marker in `sign-in.lock` keeps a removed `sign-in.json` from starting it again, and the memory state has none. A folder with neither file counts as a first start: after a restore into a new folder the 30 days run again, for cookies that still fit the password and the signing key. If the first start is killed between the marker and the file, there is no allowance and people log in again.
- **A damaged or unreadable file refuses every session and every sign-in.** Brick Work never replaces it; the user moves it away.
- **Without a writable folder the state lives in memory,** and sessions end at every restart.

## Consequences

- A login is needed at least every 30 days.
- The file can be left out of a backup. Brick Work makes it again and the user logs in again.
- Since [#2039](https://github.com/Ulef1005/brick-work/issues/2039), the page "Sign-in and devices" has a button for signing out everywhere.

## Links

- Issues: [#2036](https://github.com/Ulef1005/brick-work/issues/2036)
- Code: `brickwork/core/signin.py`, `brickwork/web/auth.py`
