# 0059. The 3D model of a set nobody owns is looked for only on a tap

- **Status:** accepted
- **Date:** 2026-12-28
- **Decided by:** the owner, in [#1586](https://github.com/Ulef1005/brick-work/issues/1586)

## Context

A set page also opens for a set that is known only to the read-only catalogue. A person wants to see the set's 3D model before buying it. Owned and wished sets are looked up by themselves; a set nobody owns or wishes is not.

## Decision

- **Nothing is stored or searched before the tap.** Opening the page writes no row and sends no request.
- **The tap makes the item row and queues the lookup with the download.** It uses the existing `omr` job.
- **There is no background recheck for such a set.**

## What was weighed

- **Looking by itself when the page opens.** Rejected by the owner: a page view should not store or send anything.

## Consequences

- A set row without a copy or a wish exists after a tap.
- A "none" answer can be asked again by a tap after 28 days.
- A read-only instance and one without a model source offer no lookup.

## Links

- Issues: [#1586](https://github.com/Ulef1005/brick-work/issues/1586), [#1979](https://github.com/Ulef1005/brick-work/issues/1979)
- Code: `brickwork/core/model_fetch.py`
