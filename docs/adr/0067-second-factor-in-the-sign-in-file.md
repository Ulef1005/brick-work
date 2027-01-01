# 0067. A second factor in the sign-in file

- **Status:** accepted; amends [0064](0064-browser-sessions-end-after-30-days.md) (`BW_SECOND_FACTOR=off` sets a damaged file aside)
- **Date:** 2027-01-01
- **Decided by:** brick-work session, in [#2037](https://github.com/Ulef1005/brick-work/issues/2037)

## Context

The password is the only thing that protects a sign-in. A second factor needs a secret, recovery codes and a count of wrong codes that every process serving the login page sees, and a way back in for the owner of the server. This decision covers the part without screens.

## Decision

- **Authenticator codes follow RFC 6238, made with the standard library.** One step on each side is accepted, a step is used once, and a code is checked and stored under the file lock in one step.
- **The secret is encrypted with the key of the source keys,** so a copy of `sign-in.json` alone does not give it away. When that key is missing or changed, authenticator codes are refused with a clear error and the password alone is never enough. Recovery codes still work, because they are hashes, and so does the off setting. No new key is made while checking.
- **Ten recovery codes of 80 random bits,** stored as hashes, each used once.
- **Wrong codes are counted per client address and per login.** The file holds two counts per login, with the same limits and the upper limit of the login back-off. One is for the codes at sign-in. The other is for the signed-in pages that ask for password and code together: set-up, changing the factor and "Confirm it is you". On those pages a wrong password and a wrong code count alike, and the answer does not tell which was wrong. A block of one count does not block the other, so a stolen session cannot block the authenticator codes at sign-in. The wait per client address is shared: wrong tries on the signed-in pages also slow down the sign-in page for that address. Recovery codes stay outside both: a stranger must not lock the owner out.
- **Set-up takes two steps:** a secret is pending until a code from it is confirmed. Confirming ends every session.
- **A read-only instance refuses set-up and removal on request,** not signing in. The off setting still works there (see below).
- **`BW_SECOND_FACTOR=off` removes the second factor once, not at every start:** a start that finds nothing to remove changes nothing and keeps the sessions. It also works on a read-only instance, on purpose, because it is the owner's way back in. It also sets a damaged file aside as `sign-in.json.damaged`. An earlier `.damaged` file is kept; the next one gets the next free name (`.damaged-2`, `.damaged-3` and so on). While the setting is set, no second factor is set up and no new recovery codes are made.
- **Without a writable folder no second factor can be set up;** it is never kept in memory only.

After the password, the browser keeps only a half-done state for five minutes, bound to the browser, the password and the epoch. "Confirm it is you" lasts ten minutes (used by [#2040](https://github.com/Ulef1005/brick-work/issues/2040)).

The check before a revoked token is restored sits in `core/tokens.py`, so every way to undo meets it. The web layer tells the core through a context variable, which is set for browser requests only.

The check covers work done inside the request. A new thread or pool does not see the variable. No browser route hands an undo to one today; such a route would have to confirm before it starts the thread.

## Consequences

- Whoever can remove `sign-in.json` or set the environment can remove the second factor. They own the server.
- Going back to an older release ignores the second factor.
- A restored database does not change it.
- When the clock is set back, authenticator codes are refused until it has caught up. Recovery codes work.
- Someone who knows the password can keep the wait for authenticator codes at sign-in running by entering wrong codes. Recovery codes are the way in then. Whoever holds a signed-in browser can do the same for the signed-in pages. Their wrong tries also make their own address wait at sign-in. Behind a proxy without `BW_TRUSTED_PROXIES` all visitors share one address, so everybody waits.
- Since [#2039](https://github.com/Ulef1005/brick-work/issues/2039), the page "Sign-in and devices" sets up and manages the second factor.

## Links

- Issues: [#2037](https://github.com/Ulef1005/brick-work/issues/2037)
- Code: `brickwork/core/signin.py`, `brickwork/core/throttle.py`, `brickwork/web/auth.py`
